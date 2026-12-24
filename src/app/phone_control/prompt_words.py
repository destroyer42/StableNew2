"""A recorded prompt as a phone is sent it, and whether what came back still says the same."""

from __future__ import annotations

import re
from pathlib import PureWindowsPath

#: A drive or share path inside a prompt. A prompt's own ``\(`` escapes are not paths and stay.
_PATH = re.compile(r"(?<!\w)[A-Za-z]:[\\/][^\s,;\"'()]*|\\\\[^\s,;\"'()\\]+\\[^\s,;\"'()]*")


def unchanged_words(sent: str, recorded: str, limit: int) -> bool:
    """Whether ``sent`` says what the picture recorded, or what the phone was shown of it."""

    def line(text: str) -> str:
        return " ".join(text.split())

    seen = (recorded, shown_words(recorded, len(recorded)), shown_words(recorded, limit))
    return line(sent) in {line(text) for text in seen}


def shown_words(text: str, limit: int) -> str:
    """A recorded prompt as the phone is sent it: no drive or share path, within the transport bound."""

    reduced = _PATH.sub(lambda found: PureWindowsPath(found.group(0)).name, text)
    return reduced[:limit]
