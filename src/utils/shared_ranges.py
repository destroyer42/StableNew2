"""The ranges that the phone forms, the PC cards and the batch inbox share: one definition each.

Plain numbers only (no Tk, no network, no imports), so any layer may read them. These are the outer bounds of what a
person or a file may ask for. A model's own narrower range (a few-step model, an exact profile, a backend graph) still
wins, and limits on frames, pixels or memory belong to each engine, not here.
"""

from __future__ import annotations

from typing import Final

#: Sampling steps and CFG of a picture stage. The backends refuse more steps than this, so no form offers them.
MIN_STEPS: Final = 1
MAX_STEPS: Final = 150
#: The most steps a saved recipe or startup default may hold and still load. Never raise a form to it: nothing runs
#: above ``MAX_STEPS``.
MAX_STORED_STEPS: Final = 200
MIN_CFG: Final = 0.0
MAX_CFG: Final = 30.0

#: Width and height on the phone's create form and the PC's size pickers.
MIN_CREATE_SIDE: Final = 256
MAX_CREATE_SIDE: Final = 2048

#: Seeds: pictures take 32 bits; video engines admit 31.
MAX_IMAGE_SEED: Final = 2**32 - 1
MAX_VIDEO_SEED: Final = 2**31 - 1

#: Pictures in one clip batch on the PC, and items in one phone action (a phone clip batch included). They differ on
#: purpose, so do not "fix" one to match the other: the PC reads a folder, while a phone action is one request through
#: the gateway, whose size and upload limits and the page's selection sit behind the 50 (PHONE-BATCH OD-B1).
MAX_CLIP_BATCH: Final = 1000
MAX_PHONE_ACTION_ITEMS: Final = 50

#: Characters of a picture's prompt and negative prompt.
MAX_PROMPT: Final = 4000
MAX_NEGATIVE_PROMPT: Final = 2000

#: Mask and outpaint edits.
MIN_EDIT_DENOISE: Final = 0.01
MAX_EDIT_DENOISE: Final = 1.0
MAX_MASK_BLUR: Final = 64
MAX_MASK_PADDING: Final = 256
MAX_OUTPAINT_SIDE: Final = 2048

#: ControlNet strength.
MIN_CONTROLNET_WEIGHT: Final = 0.0
MAX_CONTROLNET_WEIGHT: Final = 2.0
