// PHONE-UX-18A: the "create" wording: what each Create card does and why it cannot run. Strict JSON between the markers (see labels.js).

export const create =
  /* labels:begin */
  {
    "none": "Nothing to run from here yet.",
    "row_ask": "Ask the AI for variations",
    "recent": {
      "title": "Recent",
      "summary": "What you asked the PC to make, to run again with changes.",
      "none": "Nothing has been sent from this phone yet.",
      "again": "Run again with changes",
      "rows": "Rows picked: {n}",
      "picture": "Picture",
      "clip": "Clip",
      "pack_changed": "The pack changed on the PC, so this run cannot be set up again."
    },
    "needs_queue": "This phone may not queue work on the PC.",
    "item": {
      "title": "From a picture or clip",
      "summary": "Fix it, edit its prompt, make a clip or run it again.",
      "looking": "Looking for pictures and clips…",
      "pick": "Pick a picture or clip to start from.",
      "empty": "There are no pictures or clips to start from yet.",
      "unreachable": "The PC is not reachable from this phone.",
      "tile_picture": "Picture {n}",
      "tile_clip": "Clip {n}",
      "clip": "Clip",
      "with_picture": "Start from this picture",
      "with_clip": "Start from this clip",
      "fix_face": "Draw the face again, in more detail.",
      "fix_hands": "Draw the hands again.",
      "fix_both": "Do both in one go.",
      "prompt_edit": "Change the words and make it again.",
      "make_video": "Make this picture move.",
      "continue_clip": "Go on from this clip's last frame.",
      "again": "Run again with changes",
      "again_picture": "The same recipe, with other steps, CFG or seed.",
      "again_clip": "The same clip, with other words or options.",
      "pictures_fix": "Only a picture can be fixed.",
      "pictures_prompt": "Only a picture's prompt can be edited.",
      "no_again": "The PC has not offered this yet."
    },
    "packs": {"title": "Prompt packs", "summary": "Pick rows from a pack and queue them on the PC.", "off": "The PC has not sent any prompt packs."},
    "clips": {"title": "Clip lab", "summary": "Make clips from pictures and compare the results.", "off": "The PC has not sent its clip engines."},
    "learn": {"title": "Learning tests", "summary": "Try one setting on a picture and rate the results.", "off": "The PC has not sent any learning tests."},
    "movements": {"title": "Movements", "summary": "Look through the motions a clip can follow.", "off": "The PC has not sent any movements."},
    "recipes": {"title": "Recipes", "summary": "Use saved settings again under a name.", "off": "The PC has not sent its recipes."}
  }
  /* labels:end */
;
