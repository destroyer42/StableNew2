"""PHONE-UX-22: how a phone asks for a page of a list, and how an unchanged one is answered.

A phone that sends none of ``limit``, ``after`` and ``version`` gets the whole list as it always did, so an app loaded
before a deploy keeps working. Sending any of them asks for a page: the list, ``next`` (the ``after`` of the following
page, ``None`` at the end), ``totals`` of the whole list and ``version``, a digest of the answer. A phone that sends
back the ``version`` it holds for the same request is told ``unchanged`` instead. ``version=`` holds none.

The version is made from the answer itself, so nothing that changes it (a decision, a PC sync, a media file that has
gone) can be missed. The list is still read; what is saved is sending it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from .errors import GatewayError
from .listing import PAGE_MAX

PAGE_DEFAULT = 100


@dataclass(frozen=True)
class Asked:
    after: str | None
    limit: int
    version: str | None

    def answer(self, body: dict[str, Any], **always: Any) -> JSONResponse:
        """``body`` with its version, or only that it is unchanged. ``always`` goes with both and is not versioned."""

        text = json.dumps(body, sort_keys=True, separators=(",", ":"))
        version = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        held = {"unchanged": True} if self.version == version else body
        return JSONResponse({**always, **held, "version": version})


def asked(request: Request) -> Asked | None:
    """The page the request asks for, or ``None`` for the whole list as before."""

    query = request.query_params
    if not {"limit", "after", "version"} & set(query.keys()):
        return None
    limit = query.get("limit", str(PAGE_DEFAULT))
    if not (limit.isascii() and limit.isdigit() and 1 <= int(limit) <= PAGE_MAX):
        raise GatewayError(422, "invalid_request")
    return Asked(query.get("after"), int(limit), query.get("version"))


def section_page(
    sections: list[dict[str, Any]], order: tuple[str, ...], page: Asked
) -> dict[str, Any]:
    """One page of the section rows, which come in ``order``; ``after`` is the last section id already sent."""

    if page.after is not None and page.after not in order:
        raise GatewayError(422, "invalid_request")
    start = order.index(page.after) + 1 if page.after is not None else 0
    rest = [entry for entry in sections if order.index(entry["id"]) >= start]
    listed = rest[: page.limit]
    return {
        "sections": listed,
        "next": listed[-1]["id"] if len(rest) > len(listed) else None,
        "totals": {name: sum(entry[name] for entry in sections) for name in ("unreviewed", "new")},
    }
