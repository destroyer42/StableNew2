"""Plain positive words in place of the packs' own, so the pictures are fit to be rated.

The words are in ``plain_prompts.txt``. No saved global word and no face pass word of a pack goes with them: every
pair gets the one short ``NEGATIVE``, and a plan that still holds another such word is not frozen. A pack whose LoRA is there for nudity or a body part is left out: with words
about clothed adults that LoRA would still draw what it was made for.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.comfy_facepass.plan import PlanRefused

KEPT_PROMPTS = Path(__file__).with_name("plain_prompts.txt")
NEGATIVE = "blurry, low quality, distorted, deformed"
#: The global words of a plain plan, in place of the saved ones.
POLICY = {
    "positive_enabled": False,
    "positive_text": "",
    "negative_enabled": True,
    "negative_text": NEGATIVE,
}

#: Found anywhere in a LoRA's name or trigger words; no everyday word holds one of these.
_ANYWHERE = re.compile(
    r"nude|nudity|naked|nsfw|topless|bottomless|undress|breast|boob|nipple|areola|penis|vagina|pussy|genital|cleavage"
    r"|buttock|butthole|blowjob|hentai|porn"
)
#: Found only as a whole word (``glass`` and ``brass`` are not ``ass``).
_WHOLE = frozenset("ass asses butt butts tits sex cock anus cum feet foot thigh thighs".split())


def for_the_body(words: str) -> bool:
    """Whether a LoRA's name or trigger words say it is there for nudity or a body part."""

    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words).casefold()
    return bool(_ANYWHERE.search(split)) or not _WHOLE.isdisjoint(re.findall(r"[a-z]+", split))


def read_prompts(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise PlanRefused(f"the prompts file cannot be read: {exc}") from exc
    lines = [line.strip() for line in text.splitlines()]
    found = [line for line in lines if line and not line.startswith("#")]
    if not found:
        raise PlanRefused("the prompts file holds no prompt")
    return found


def _terms(text: str) -> set[str]:
    return {
        term for part in re.split(r"[,\n]", text) if (term := " ".join(part.split()).casefold())
    }


def _word_fields(value: Any, named: bool = False) -> Iterator[str]:
    """Every text stored under a key that speaks of a prompt or of negative words."""

    if isinstance(value, str):
        if named:
            yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).casefold()
            yield from _word_fields(item, named or "prompt" in name or "negative" in name)
    elif isinstance(value, Iterable):
        for item in value:
            yield from _word_fields(item, named)


def held_in(entry: Any, held: Sequence[str], allowed: Sequence[str]) -> list[str]:
    """The ``held`` words that a planned pair still holds. ``allowed``: the words the plan gives every pair."""

    keep = set().union(*(_terms(text) for text in allowed))
    unwanted = set().union(*(_terms(text) for text in held)) - keep
    if not unwanted:
        return []
    found = set().union(*(_terms(text) for text in _word_fields(entry)))
    return sorted(unwanted & found)
