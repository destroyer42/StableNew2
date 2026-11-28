"""PHONE-CONTROL P4 (CTL-CLIPS), reserved: the ``rerun_clip`` action, and settings and variants on ``make_video``
and ``continue_clip``.

Until the package lands, the base handler refuses them.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
