"""PHONE-CONTROL P6 (CTL-LEARN), reserved: the ``learning_experiment`` and ``learning_proposal`` controls.

Until the package lands, the base handler refuses them.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
