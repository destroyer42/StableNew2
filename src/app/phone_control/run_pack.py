"""PHONE-CONTROL P3 (CTL-PACKS), reserved: the ``run_pack`` control and its settings set.

Until the package lands, the base handler refuses it.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
