"""Model-name matching for the exporter: the two sources name the same model differently.

``canonical_key(area, name)`` returns a stable key. The first rule whose pattern matches the lower-cased name wins; a
name no rule knows keeps its own slug and is reported as unmatched when only one source has it. Rules are ordered most
specific first. A name spelled as a checkpoint file (folder, extension, hash suffix) is cut to its base name first.
Add a line here when the exporter lists a name that should have matched.
"""

from __future__ import annotations

import re

from src.utils.checkpoint_identity import CHECKPOINT_EXTENSIONS, checkpoint_stem

# Only a hex hash: other bracketed text ("[inpaint]") can be what tells two models apart.
_HASH_SUFFIX = re.compile(r"\s*\[[0-9a-f]{8,64}\]$", re.IGNORECASE)

# (area, pattern, key). Patterns run on the lower-cased name with spaces, dots and underscores kept.
_RULES: tuple[tuple[str, str, str], ...] = (
    ("image", r"klein.*9b|klein-9b", "klein-9b"),
    ("image", r"klein.*4b|klein4b", "klein-4b"),
    ("image", r"z-?image.*juggernaut|zimage-juggernaut", "zimage-juggernautz"),
    ("image", r"z-?image.*bf16|zimage-bf16", "zimage-bf16"),
    ("image", r"z-?image.*fp8|zimage-fp8", "zimage-fp8"),
    ("image", r"flux\.?1.*schnell|flux1-schnell", "flux1-schnell"),
    ("image", r"flux\.?1.*dev|flux1-dev", "flux1-dev"),
    ("image", r"ideogram.?4\.?6|ideogram46", "ideogram-46"),
    ("image", r"ideogram.?4|ideogram4", "ideogram-4"),
    ("image", r"qwen.?edit|qwen-image-edit", "qwen-edit-2511"),
    ("image", r"qwen.?image.*turbo|qwen.*2\.?1.*turbo", "qwen-21-turbo"),
    ("image", r"qwen.?image.*20b|qwen20b", "qwen-20b"),
    ("image", r"qwen.?image.*2\.?1|qwen21|qwen 2\.1", "qwen-21"),
    ("image", r"hades", "sdxl-hades"),
    ("image", r"photomomentum", "sdxl-photomomentum"),
    ("image", r"^sdxl(\s+family)?$", "sdxl"),
    ("video", r"fun.?control.*canny|fun canny|canny", "fun-canny"),
    ("video", r"fun.?control.*pose|fun pose", "fun-pose"),
    ("video", r"funcontrol", "fun-control"),
    ("video", r"animate.?2.*continu", "animate-2-continue"),
    ("video", r"animate.?2.*prompt", "animate-2-prompt"),
    ("video", r"animate.?2", "animate-2"),
    ("video", r"wan.?move|wanmove", "wan-move"),
    ("video", r"magref", "magref"),
    ("video", r"svi", "svi"),
    ("video", r"svd", "svd"),
    ("video", r"hunyuan.*8.?step", "hunyuan-8step"),
    ("video", r"hunyuan", "hunyuan"),
    ("video", r"ltx.*(flf|start.?and.?end|start-end)", "ltx-flf"),
    ("video", r"ltx.*audio", "ltx-audio"),
    ("video", r"ltx", "ltx"),
    ("video", r"ti2v.*720|ti2v_5b_i2v_720p", "ti2v-720"),
    ("video", r"ti2v", "ti2v-480"),
    ("video", r"a14b.*(flf|start.?and.?end|start-end)", "a14b-flf"),
    ("video", r"a14b.*standard|a14bstd", "a14b-standard"),
    ("video", r"a14b.*(full_picture|full picture|default|ck)|^a14b$", "a14b-default"),
    ("gateway", r"qwen3-vl|qwen3vl", "qwen3-vl-8b"),
    ("gateway", r"uncensored|abliterated", "qwen35-4b-uncensored"),
    ("gateway", r"lfm3-vl|lfm3vl", "lfm3-vl-2b"),
    ("gateway", r"lfm3.*(worker|1\.7b)(?!.*gguf)|^lfm3-1\.7b$|^lfm3:1\.7b$", "lfm3-1.7b"),
    ("gateway", r"gemma", "gemma-4-12b"),
    ("gateway", r"florence", "florence-2"),
    ("gateway", r"sam 2|sam2", "sam-2.1"),
    ("gateway", r"insightface|buffalo", "insightface-buffalo"),
    ("gateway", r"yunet", "yunet"),
    ("gateway", r"qwen3\.5.*4b|qwen3\.5:4b", "qwen35-4b"),
)
_COMPILED = tuple((area, re.compile(pattern), key) for area, pattern, key in _RULES)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


def _base_name(name: str) -> str:
    """``sdxl\\Name.safetensors [a1b2c3d4]`` -> ``Name``. A written name with a slash in it is left alone."""

    text = _HASH_SUFFIX.sub("", str(name).strip())
    is_file = text.lower().endswith(CHECKPOINT_EXTENSIONS)
    is_path = " " not in text and ("/" in text or "\\" in text)
    return checkpoint_stem(text) if is_file or is_path else text


def canonical_key(area: str, name: str) -> str:
    base = _base_name(name)
    text = base.lower()
    if area == "gateway" and str(name).lower().strip().endswith(".gguf"):
        text += " gguf"  # a rule keeps GGUF builds apart; dropping the extension must not undo that
    for rule_area, pattern, key in _COMPILED:
        if rule_area == area and pattern.search(text):
            return key
    return "~" + slug(base)  # "~" marks a name no rule knows


def is_known(key: str) -> bool:
    return not key.startswith("~")


def host_class(text: str) -> str:
    """One RAM class of the PC (``32 GB``, ``48 GB``, ``64 GB``), a Mac as a host of its own (``Mac 64 GB``), or
    ``unknown``. Never merges classes."""

    if re.match(r"mac\b", str(text).strip().lower()):
        ram = re.search(r"(\d+)[\s-]*gb", str(text).lower())
        return f"Mac {ram.group(1)} GB" if ram else "Mac"
    match = re.search(r"(32|48|64)\s*gb|ram_(32|48|64)gb", str(text).lower())
    if not match:
        return "unknown"
    return f"{match.group(1) or match.group(2)} GB"


def warm_cold(text: str) -> str:
    lowered = str(text).lower()
    has_warm = "warm" in lowered
    has_cold = "cold" in lowered
    if has_warm and has_cold:
        return "mixed"
    if has_warm:
        return "warm"
    if has_cold:
        return "cold"
    return "unknown"
