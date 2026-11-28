"""PHONE-CONTROL P7 (CTL-ASSIST), reserved: the ``assist`` control.

Until the package lands, the base handler refuses it.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
