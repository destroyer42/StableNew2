"""Plain positive words in place of the packs' own, so the pictures are fit to be rated.

The words are in ``plain_prompts.txt``. A pack whose LoRA is there for nudity or a body part is left out: with words
about clothed adults that LoRA would still draw what it was made for.
"""

from __future__ import annotations

import re
from pathlib import Path

from tools.qualification.comfy_facepass.plan import PlanRefused

KEPT_PROMPTS = Path(__file__).with_name("plain_prompts.txt")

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
