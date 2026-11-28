"""PHONE-CONTROL P2 (CTL-PROMPT), reserved: the ``prompt_edit`` action, and settings on ``prompt_tweak`` and
``more_like_this``.

Until the package lands, the base handler refuses them.
"""

from __future__ import annotations

from src.app.phone_control.plan import ControlHandler

HANDLER = ControlHandler()
