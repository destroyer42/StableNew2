from __future__ import annotations


class GatewayError(Exception):
    """A refused request. The caller gets ``code``, and ``reason`` where the refusal was written for the person."""

    def __init__(self, status: int, code: str, reason: str | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.reason = reason
