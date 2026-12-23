"""Desktop settings for the phone review gateway (RG-120): address, pinned certificate, sync secret, pairing,
devices, revocation and sync status, and (REVIEW-LANES) whether a job's earlier stage versions go to the phone.

Presentation only. Every action records intent on ``ReviewGatewaySync`` (which does its network and file work on its
own worker thread); this dialog reads ``status()`` snapshots on a Tk timer, so nothing here waits on the gateway.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from src.app.review_gateway_protocol import parse_timestamp
from src.app.review_gateway_store import PHONE_IDLE_LIMIT, Device, pairing_link
from src.app.review_gateway_sync import ReviewGatewaySync, SyncStatus
from src.utils.qr_code import qr_modules

_REFRESH_MS = 1000
#: REVIEW-LANES "Phone review: earlier stage versions" (D4): the shown text of each ledger value.
STAGE_VERSION_CHOICES = {
    "pair": "Pair them with the final",
    "final_only": "Final only",
}
#: PHONE-CORE PP-1: the QR is drawn in black on white whatever the theme, with the four-module quiet zone.
_QR_QUIET = 4
_QR_PIXELS = 220
_NO_PHONE_ADDRESS = (
    "Enter the phone app address to show a QR code as well. The typed code works without it."
)
_REASONS = {
    "digest_mismatch": "file changed since it was published",
    "unknown_item": "item not found",
    "revoked_device": "device revoked or not paired",
    "not_granted": "not permitted",
    "invalid_record": "invalid request",
    "favorite_with_delete": "favorite with delete",
    "archive_failed": "could not be archived",
    "admission_refused": "queue refused",
    "summary_changed": "summary changed; shown again",
    "action_unavailable": "action not possible",
    "prepare_required": "summary expired",
    "remote_update_disabled": "remote update is switched off",
    "update_unavailable": "remote update unavailable",
    "request_expired": "update request too old",
    "target_moved": "origin/main moved",
    "rate_limited": "updated less than 10 minutes ago",
    "update_in_progress": "update already running",
}


def _confirm(parent: tk.Misc, title: str, text: str) -> bool:
    return bool(messagebox.askyesno(title, text, parent=parent))


WAITING_MESSAGE = "Waiting for startup to finish; the phone review gateway starts shortly."


class ReviewGatewayDialog:
    def __init__(self, root: tk.Misc, sync: ReviewGatewaySync) -> None:
        self._root = root
        self._sync = sync
        self._dialog: tk.Toplevel | None = None
        self._timer: str | None = None
        #: Replaced by tests: a real modal would hang the run.
        self.confirm: Callable[[tk.Misc, str, str], bool] = _confirm
        self._vars: dict[str, tk.StringVar] = {}
        self._allow_queue: tk.BooleanVar | None = None
        self._stage_versions: tk.StringVar | None = None
        self._pairing_scope = "review and queueing"
        self._devices: ttk.Treeview | None = None
        self._notify: ttk.Frame | None = None
        self._notify_on: tk.BooleanVar | None = None
        self._qr: tk.Canvas | None = None
        #: The link the canvas shows now. It holds the pairing code: never log or save it.
        self._qr_link = ""
        #: AUDIT-23B: true until the startup scheduler has started the gateway worker.
        self.waiting_for_startup = False

    def open(self) -> None:
        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog.lift()
            return
        dialog = self._dialog = tk.Toplevel(self._root)
        dialog.title("Phone review gateway")
        dialog.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(dialog, padding=16)
        panel.pack(fill="both", expand=True)
        self._vars = {
            name: tk.StringVar(master=dialog)
            for name in (
                "address",
                "fingerprint",
                "secret",
                "grants",
                "status",
                "counts",
                "ratings",
                "code",
                "refusals",
                "phone_address",
                "qr_note",
                "notified",
            )
        }
        self._vars["phone_address"].set(self._sync.phone_address())
        settings = ttk.LabelFrame(panel, text="Gateway (from its install output)", padding=8)
        settings.pack(fill="x")
        for row, (label, name, hidden) in enumerate(
            (
                ("Address (host:port or the installer's https://host:port)", "address", False),
                ("Certificate SHA-256 fingerprint", "fingerprint", False),
                ("Sync secret", "secret", True),
            )
        ):
            ttk.Label(settings, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8))
            ttk.Entry(
                settings, textvariable=self._vars[name], width=56, show="*" if hidden else ""
            ).grid(row=row, column=1, sticky="ew", pady=2)
        buttons = ttk.Frame(settings)
        buttons.grid(row=3, column=1, sticky="e", pady=(6, 0))
        ttk.Button(buttons, text="Save", command=self.save).pack(side="left")
        ttk.Button(buttons, text="Forget", command=self.forget).pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Sync now", command=self._sync.sync_now).pack(
            side="left", padx=(6, 0)
        )

        status = ttk.LabelFrame(panel, text="Status", padding=8)
        status.pack(fill="x", pady=(12, 0))
        ttk.Label(status, textvariable=self._vars["status"], wraplength=460).pack(anchor="w")
        ttk.Label(status, textvariable=self._vars["counts"], wraplength=460).pack(anchor="w")
        ttk.Label(status, textvariable=self._vars["ratings"], wraplength=460).pack(anchor="w")
        ttk.Label(status, textvariable=self._vars["refusals"], wraplength=460).pack(anchor="w")
        ttk.Label(status, textvariable=self._vars["grants"], wraplength=460).pack(anchor="w")

        review = ttk.LabelFrame(panel, text="Phone review", padding=8)
        review.pack(fill="x", pady=(12, 0))
        ttk.Label(review, text="Earlier stage versions (txt2img before ADetailer, …)").pack(
            side="left"
        )
        shown = STAGE_VERSION_CHOICES.get(
            self._sync.stage_versions(), STAGE_VERSION_CHOICES["pair"]
        )
        self._stage_versions = tk.StringVar(master=dialog, value=shown)
        picker = ttk.Combobox(
            review,
            textvariable=self._stage_versions,
            values=list(STAGE_VERSION_CHOICES.values()),
            state="readonly",
            width=26,
        )
        picker.pack(side="left", padx=(8, 0))
        picker.bind("<<ComboboxSelected>>", lambda _event: self.save_stage_versions())

        pairing = ttk.LabelFrame(panel, text="Phones", padding=8)
        pairing.pack(fill="both", expand=True, pady=(12, 0))
        where = ttk.Frame(pairing)
        where.pack(fill="x", pady=(0, 6))
        ttk.Label(where, text="Phone app address (https://…)").pack(side="left")
        ttk.Entry(where, textvariable=self._vars["phone_address"]).pack(
            side="left", fill="x", expand=True, padx=8
        )
        ttk.Button(where, text="Save address", command=self.save_phone_address).pack(side="left")
        top = ttk.Frame(pairing)
        top.pack(fill="x")
        ttk.Button(top, text="Pair a phone", command=self.pair).pack(side="left")
        ttk.Button(top, text="Pair for remote update", command=self.pair_for_update).pack(
            side="left", padx=(6, 0)
        )
        ttk.Label(top, textvariable=self._vars["code"], font=("TkFixedFont", 14)).pack(
            side="left", padx=(12, 0)
        )
        self._allow_queue = tk.BooleanVar(master=dialog, value=True)
        ttk.Checkbutton(
            pairing,
            text="Allow queueing on phone (fix face or hands, more like this)",
            variable=self._allow_queue,
        ).pack(anchor="w", pady=(6, 0))
        # The QR sits here, only while there is a live code and an address to point it at.
        qr = ttk.Frame(pairing)
        qr.pack(fill="x")
        self._qr = tk.Canvas(qr, background="white", highlightthickness=0, borderwidth=0)
        self._qr_link = ""
        ttk.Label(qr, textvariable=self._vars["qr_note"], wraplength=460).pack(anchor="w")
        devices = self._devices = ttk.Treeview(
            pairing,
            columns=("label", "enrolled", "access", "state", "seen"),
            show="headings",
            height=5,
        )
        for column, heading, width in (
            ("label", "Phone", 160),
            ("enrolled", "Paired", 160),
            ("access", "Access", 150),
            ("state", "State", 80),
            ("seen", "Last seen", 160),
        ):
            devices.heading(column, text=heading)
            devices.column(column, width=width, anchor="w")
        devices.pack(fill="both", expand=True, pady=(8, 0))
        actions = ttk.Frame(pairing)
        actions.pack(anchor="e", pady=(6, 0))
        ttk.Button(actions, text="Queueing on/off", command=self.toggle_queue_selected).pack(
            side="left"
        )
        ttk.Button(actions, text="Update on/off", command=self.toggle_update_selected).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(actions, text="Revoke selected", command=self.revoke_selected).pack(
            side="left", padx=(6, 0)
        )
        # PHONE-NOTIFY: shown once the gateway has said how many (``render``); an older one never does.
        self._notify = ttk.Frame(pairing)
        switch = self._notify_on = tk.BooleanVar(master=dialog, value=True)
        ttk.Checkbutton(
            self._notify,
            text="Send notifications to phones",
            variable=switch,
            command=lambda: self._sync.set_notifications(bool(switch.get())),
        ).pack(side="left")
        ttk.Label(self._notify, textvariable=self._vars["notified"]).pack(side="left", padx=(12, 0))
        ttk.Button(panel, text="Close", command=self.close).pack(anchor="e", pady=(12, 0))
        self.refresh()

    def _parent(self) -> tk.Misc:
        return self._dialog if self._dialog is not None else self._root

    def close(self) -> None:
        if self._timer is not None:
            try:
                self._root.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        if self._dialog is not None:
            self._dialog.destroy()
        self._dialog = self._devices = self._qr = None
        self._qr_link = ""

    def save_stage_versions(self) -> None:
        """Save the chosen "earlier stage versions" setting; Final only withdraws the undecided ones sent so far."""

        if self._stage_versions is None:
            return
        shown = self._stage_versions.get()
        mode = next((key for key, text in STAGE_VERSION_CHOICES.items() if text == shown), "")
        try:
            self._sync.set_stage_versions(mode)
        except (ValueError, OSError):
            messagebox.showerror(
                "Phone review gateway", "The setting could not be saved.", parent=self._parent()
            )

    def save_phone_address(self) -> None:
        try:
            self._sync.set_phone_address(self._vars["phone_address"].get())
        except ValueError as error:
            messagebox.showerror("Phone review gateway", str(error), parent=self._parent())
            return
        except OSError:
            messagebox.showerror(
                "Phone review gateway", "The address could not be saved.", parent=self._parent()
            )
            return
        self._vars["phone_address"].set(self._sync.phone_address())
        self.render(self._sync.status())

    def _show_qr(self, code: str) -> None:
        """Draw the pairing link's QR, or remove it. It is drawn on screen only: never a file or a log line."""

        canvas = self._qr
        if canvas is None:
            return
        address = self._sync.phone_address() if code else ""
        link = pairing_link(address, code) if address else ""
        self._vars["qr_note"].set(_NO_PHONE_ADDRESS if code and not address else "")
        if link == self._qr_link:
            return
        self._qr_link = link
        canvas.delete("all")
        canvas.pack_forget()
        if not link:
            return
        modules = qr_modules(
            link
        )  # always fits: a checked address is far inside a symbol's capacity
        side = len(modules) + 2 * _QR_QUIET
        unit = max(2, _QR_PIXELS // side)
        canvas.configure(width=side * unit, height=side * unit)
        for row, cells in enumerate(modules):
            top = (row + _QR_QUIET) * unit
            for column, dark in enumerate(cells):
                if dark:
                    left = (column + _QR_QUIET) * unit
                    canvas.create_rectangle(
                        left, top, left + unit, top + unit, fill="black", width=0, tags="dark"
                    )
        canvas.pack(anchor="w", pady=(8, 0), before=canvas.master.pack_slaves()[0])

    def save(self) -> None:
        values = {name: self._vars[name].get() for name in ("address", "fingerprint", "secret")}
        try:
            self._sync.configure(values["address"], values["fingerprint"], values["secret"])
        except ValueError as error:
            messagebox.showerror("Phone review gateway", str(error), parent=self._parent())
            return
        except OSError:
            messagebox.showerror(
                "Phone review gateway",
                "Windows could not save the gateway settings.",
                parent=self._parent(),
            )
            return
        self._vars["secret"].set("")
        self.refresh()

    def forget(self) -> None:
        if self._dialog is None or not self.confirm(
            self._dialog,
            "Phone review gateway",
            "Forget the gateway and phone app addresses and the sync secret? Paired phones stay paired on "
            "the gateway.",
        ):
            return
        try:
            self._sync.forget()
        except OSError:
            messagebox.showerror(
                "Phone review gateway",
                "Windows could not remove the settings.",
                parent=self._parent(),
            )
        self._vars["phone_address"].set(self._sync.phone_address())
        self.refresh()

    def pair(self) -> None:
        self._pair(allow_update=False)

    def pair_for_update(self) -> None:
        """The remote-update offer (LAUNCH-UPDATE-2, D2): a new pairing with the ``admin`` grant. A paired phone's
        grant can also be turned on or off with "Update on/off" (PHONE-UPDATE-TOGGLE)."""

        if self._dialog is None or not self.confirm(
            self._dialog,
            "Pair for remote update",
            "The phone that enters this code can ask this PC to update to the merged origin/main and restart "
            "StableNew, as well as review. It still needs 'Allow remote update' switched on in the Update dialog. "
            "If the phone is already paired, it replaces that pairing on the phone; revoke the old entry here.",
        ):
            return
        self._pair(allow_update=True)

    def _pair(self, *, allow_update: bool) -> None:
        allow_queue = bool(self._allow_queue.get()) if self._allow_queue is not None else False
        self._pairing_scope = "review and queueing" if allow_queue else "review only"
        if allow_update:
            self._pairing_scope += " and remote update"
        try:
            code = self._sync.create_pairing(allow_queue=allow_queue, allow_update=allow_update)
        except (OSError, ValueError):
            messagebox.showerror(
                "Phone review gateway",
                "A pairing code could not be created.",
                parent=self._parent(),
            )
            return
        self._vars["code"].set(f"Code: {code}  (5 minutes, {self._pairing_scope})")
        self._show_qr(code)

    def toggle_queue_selected(self) -> None:
        devices = self._devices
        if devices is None or not devices.selection():
            return
        device_id = str(devices.selection()[0])
        current = next((d for d in self._sync.status().devices if d.device_id == device_id), None)
        if current is None or current.revoked:
            return
        try:
            self._sync.set_queue(device_id, "queue" not in current.scopes)
        except OSError:
            messagebox.showerror(
                "Phone review gateway", "The change could not be saved.", parent=self._parent()
            )
        self.refresh()

    def toggle_update_selected(self) -> None:
        """PHONE-UPDATE-TOGGLE: turn the selected phone's update grant on (after asking) or off (at once)."""

        devices = self._devices
        if devices is None or self._dialog is None or not devices.selection():
            return
        device_id = str(devices.selection()[0])
        current = next((d for d in self._sync.status().devices if d.device_id == device_id), None)
        if current is None or current.revoked:
            return
        allow = "admin" not in current.scopes
        if allow:
            label = current.label or device_id[:12]
            text = (
                f"Let {label} update this PC? It can then ask this PC to update to the merged origin/main and "
                "restart StableNew. Queued jobs resume after the restart; nothing is installed."
            )
            if self._sync.remote_update_allowed() is False:
                text += (
                    "\n\n'Allow remote update' is switched off in the Update dialog, so its requests are refused "
                    "until you switch it on there."
                )
            if not self.confirm(self._dialog, "Update on", text):
                return
        try:
            self._sync.set_update(device_id, allow)
        except OSError:
            messagebox.showerror(
                "Phone review gateway", "The change could not be saved.", parent=self._parent()
            )
        self.refresh()

    def revoke_selected(self) -> None:
        devices = self._devices
        if devices is None or self._dialog is None:
            return
        selected = devices.selection()
        if not selected:
            return
        device_id = str(selected[0])
        label = str(devices.item(device_id, "values")[0])
        if not self.confirm(
            self._dialog,
            "Revoke phone",
            f"Revoke {label}? Its decisions are refused from now on.",
        ):
            return
        try:
            self._sync.revoke(device_id)
        except OSError:
            messagebox.showerror(
                "Phone review gateway", "The revocation could not be saved.", parent=self._parent()
            )
        self.refresh()

    def refresh_now(self) -> None:
        """Redraw once from the sync now (the periodic refresh keeps running)."""
        if self._dialog is not None and self._dialog.winfo_exists():
            self.render(self._sync.status())

    def refresh(self) -> None:
        self._timer = None
        if self._dialog is None or not self._dialog.winfo_exists():
            return
        self.render(self._sync.status())
        self._timer = self._root.after(_REFRESH_MS, self.refresh)

    def render(self, status: SyncStatus) -> None:
        if self.waiting_for_startup:
            self._vars["status"].set(WAITING_MESSAGE)
        else:
            self._vars["status"].set(
                status.message + (f"  Gateway: {status.address}" if status.address else "")
            )
        self._vars["counts"].set(
            f"Published {status.published}; waiting to publish {status.pending_publish}; "
            f"refused {status.refused}. Last publish {status.last_publish_at or 'never'}; "
            f"last pull {status.last_pull_at or 'never'}."
        )
        self._vars["ratings"].set(_ratings_text(status))
        refusals = ", ".join(
            _REASONS.get(reason, reason) for _at, reason in status.recent_refusals[:3]
        )
        self._vars["refusals"].set(f"Recent refusals: {refusals}" if refusals else "")
        expired = {device.device_id for device in status.devices if _expired(device, status)}
        notes = (
            _EXPIRED_NOTE if expired else "",
            _unknown_phone_text(status),
            _grants_text(status),
        )
        self._vars["grants"].set(" ".join(note for note in notes if note))
        self._render_notify(status)
        if status.pairing_code:
            self._vars["code"].set(
                f"Code: {status.pairing_code}  (5 minutes, {self._pairing_scope})"
            )
        elif self._vars["code"].get():
            self._vars["code"].set("")
        self._show_qr(status.pairing_code)
        devices = self._devices
        if devices is None:
            return
        wanted = {device.device_id: device for device in status.devices}
        for existing in devices.get_children():
            if existing not in wanted:
                devices.delete(existing)
        for device in status.devices:
            values = (
                device.label or device.device_id[:12],
                device.enrolled_at,
                ", ".join(
                    {"admin": "update"}.get(scope, scope)
                    for scope in ("review", "queue", "admin")
                    if scope in device.scopes
                ),
                "revoked"
                if device.revoked
                else "Expired"
                if device.device_id in expired
                else "active",
                device.last_seen_at or "not reported",
            )
            if devices.exists(device.device_id):
                devices.item(device.device_id, values=values)
            else:
                devices.insert("", "end", iid=device.device_id, values=values)

    def _render_notify(self, status: SyncStatus) -> None:
        if self._notify is None or self._notify_on is None:
            return
        if status.notified_phones is None:
            self._notify.pack_forget()
            return
        wanted = status.notify_wanted
        self._notify_on.set(status.notify_allowed if wanted is None else wanted)
        self._vars["notified"].set(_notified_text(status))
        self._notify.pack(anchor="w", pady=(6, 0))


def _notified_text(status: SyncStatus) -> str:
    """PHONE-NOTIFY: how many phones asked for notifications, and whether the gateway sends them."""

    phones = status.notified_phones
    text = {0: "No phone has", 1: "1 phone has"}.get(phones or 0, f"{phones} phones have")
    text += " notifications turned on."
    if status.notify_wanted is not None:
        return f"{text} The change is sent to the gateway on the next sync."
    return text if status.notify_allowed else f"{text} None are sent while this is off."


def _ratings_text(status: SyncStatus) -> str:
    """RATING-LOOP-2: the phone's rated sets that this PC has not taken in yet. Empty when the gateway does not say."""

    waiting = status.ratings_waiting
    if waiting is None:
        return ""
    return (
        f"Rated sets from phones: {waiting or 'none'} waiting at the gateway; "
        f"last one applied {status.ratings_applied_at or 'never'}."
    )


_EXPIRED_NOTE = f"A phone marked Expired was not used for {PHONE_IDLE_LIMIT.days} days. Create a pairing code to pair it again."


def _expired(device: Device, status: SyncStatus) -> bool:
    """PHONE-IDLE-EXPIRY, judged as of the last pull: a PC that has not synced for long calls no phone expired."""

    if device.revoked or not status.last_pull_at:
        return False
    seen = parse_timestamp(device.last_seen_at or device.enrolled_at)
    return parse_timestamp(status.last_pull_at) - seen > PHONE_IDLE_LIMIT


def _unknown_phone_text(status: SyncStatus) -> str:
    """PHONE-PAIRING-TIGHTEN: the gateway listed a phone that was not paired from this PC."""

    if not status.unknown_phone_removed_at:
        return ""
    return (
        f"A phone that was not paired from this PC was removed from the gateway at {status.unknown_phone_removed_at}. "
        "If it was yours, pair it again here."
    )


def _grants_text(status: SyncStatus) -> str:
    """PHONE-UPDATE-TOGGLE: what the gateway has not been told yet about phones' update and queueing grants."""

    if not status.grants_waiting:
        return ""
    if status.gateway_lacks_grants:
        return (
            "The gateway needs its update before it takes a phone's Update or Queueing change. "
            "The change already counts on this PC and is sent once the gateway is updated."
        )
    return "A phone's Update or Queueing change is sent to the gateway on the next sync."


class ReviewGatewayControl:
    """Lifecycle owner: the worker starts after the window is up and is signalled (not joined) on shutdown."""

    def __init__(self, root: tk.Misc, sync: ReviewGatewaySync, *, deferred: bool = False) -> None:
        self.sync = sync
        self.dialog = ReviewGatewayDialog(root, sync)
        self.dialog.waiting_for_startup = deferred

    def start(self) -> None:
        self.dialog.waiting_for_startup = False
        self.sync.start()
        if self.dialog._dialog is not None and self.dialog._dialog.winfo_exists():
            self.dialog.refresh_now()

    def shutdown(self) -> None:
        self.sync.stop(timeout=0)


def install_review_gateway_control(
    root: tk.Tk, app: Any, header: ttk.Frame, *, deferred: bool = False
) -> ReviewGatewayControl:
    from src.app.runtime_stack import build_review_gateway_sync

    control = ReviewGatewayControl(root, build_review_gateway_sync(app), deferred=deferred)
    button = ttk.Button(
        header, text="Phone Review", style="Secondary.TButton", command=control.dialog.open
    )
    button.grid(row=0, column=header.grid_size()[0], padx=4, pady=4)
    if not deferred:  # AUDIT-23B: a deferred control is started by the startup scheduler
        root.after(0, control.start)
    return control
