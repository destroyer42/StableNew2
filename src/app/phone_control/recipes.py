"""PHONE-CONTROL P5 (CTL-RECIPES), reserved: the ``recipe_save`` and ``recipe_delete`` controls.

Until the package lands, the base handler refuses them.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
