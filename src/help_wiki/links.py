"""Asks the sites the help pages link to whether the address still works. Only ``tools/help_wiki.py links`` runs it."""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping

from src.help_wiki.pages import HelpPage

#: Says nothing about who runs it.
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; link-check)", "Accept": "*/*"}
TIMEOUT_S = 20.0
#: The page is not there. Other answers (403, 429, 5xx) can mean that the site refuses programs or is down today.
GONE = frozenset({404, 410})


def addresses(pages: Mapping[str, HelpPage]) -> dict[str, list[str]]:
    """Each outside address with the pages that name it."""

    found: dict[str, list[str]] = {}
    for page in pages.values():
        said = [row["url"] for row in page.header.get("links") or []]
        said += [span[2] for _kind, spans in page.blocks for span in spans if span[0] == "link"]
        for url in dict.fromkeys(said):
            found.setdefault(url, []).append(page.id)
    return dict(sorted(found.items()))


def ask(url: str) -> int:
    """The status of a plain GET, or 0 when no site answered."""

    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers=HEADERS), timeout=TIMEOUT_S
        ) as answer:
            return int(answer.status)
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0


def check(
    pages: Mapping[str, HelpPage], get: Callable[[str], int] = ask, wait_s: float = 5.0
) -> tuple[list[str], list[str]]:
    """``(broken, unsure)``: addresses that are gone, and those whose site gave no useful answer after a second try."""

    broken, unsure = [], []
    for url, names in addresses(pages).items():
        status = get(url)
        if status != 200 and status not in GONE:
            time.sleep(wait_s)
            status = get(url)
        line = f"{url} ({', '.join(names)}): {status or 'no answer'}"
        if status in GONE or status == 0:
            broken.append(line)
        elif not 200 <= status < 300:
            unsure.append(line)
    return broken, unsure
