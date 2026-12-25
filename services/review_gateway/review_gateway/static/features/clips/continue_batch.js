// BATCH-CONTINUE: the Continue sheet for many clips. The same fields as one clip's (continue.js): the motion words, the
// scene and negative prompts, which frame to continue from, the length, helper LoRAs and a recipe. Each clip keeps its
// own words unless a box is typed in, and what is typed applies to all of them; a clip's own words are not fetched (the
// PC reads them for each clip when it prepares it). Nothing here asks the PC: the loop in features/batch does.

import { recipesEditable, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { field } from "../../core/parts.js";
import { SHARPEST, SKIPPED, MOTION_MAX, WORDS_MAX, growing } from "./continue.js";
import { chipRow, cleanLine, negativeNote, SETTINGS_VERSION, SHORT } from "./form.js";
import { helperPicker, takesHelpers } from "./helpers.js";
import { cut, seconds } from "../../core/applied.js";

const OWN = "Empty: each clip's own";

// ``ask(params, back)`` takes the sheet's request; ``frame`` draws the sheet (sheets.js).
export function continueBatchSheet(items, frame, ask, lines) {
  const many = items.length;
  const words = {
    motion: growing("Motion", "Motion · what happens next", OWN, MOTION_MAX, true),
    prompt: growing("Scene prompt", "Scene prompt", OWN, WORDS_MAX),
    negative: growing("Negative prompt", "Negative prompt", OWN, WORDS_MAX),
  };
  words.negative.input.dataset.hook = "clips.negative";
  const start = chipRow("Start from", () => {});
  start.fill([
    [SHARPEST, "Sharpest near end"],
    ["last", "Last frame"],
  ]);
  const length = chipRow("Length", () => {});
  length.fill([["", "Each clip's own"], ...SHORT]);
  // Helpers unless a clip is known to run a workflow without them; "As it was" keeps each clip's own.
  const catalog = recipesEditable() ? section("engines")?.body?.helper_loras : null;
  const helpers = helperPicker(catalog && items.every(takesHelpers(catalog)) ? catalog : null, { keep: true, was: null });
  const note = el("p", { class: "muted", role: "status" });
  const showNote = () => {
    const typed = Object.values(words).some((box) => cleanLine(box.input.value));
    note.textContent = typed
      ? `What you type is used for all ${many} clips; an empty box keeps each clip's own.`
      : `Empty boxes keep each clip's own words. What you type is used for all ${many} clips.`;
  };
  for (const box of Object.values(words)) box.input.addEventListener("input", showNote);
  showNote();

  const asked = () => (length.value() ? { duration_seconds: Number(length.value()) } : {});
  const typed = () => {
    const found = {};
    for (const [key, box] of Object.entries(words)) if (cleanLine(box.input.value)) found[key] = cleanLine(box.input.value);
    return found;
  };
  const read = () => {
    const settings = { ...asked(), ...typed(), ...helpers.settings() };
    if (start.value() !== SHARPEST) settings.frame = start.value();
    return { params: Object.keys(settings).length ? { settings, settings_version: SETTINGS_VERSION } : {} };
  };
  // What a recipe holds: every field as it stands.
  const held = () => (recipesEditable() ? { ...asked(), ...typed(), ...helpers.all(), frame: start.value() } : { ...asked(), ...typed() });
  const apply = (wanted, report) => {
    const length_s = wanted.duration_seconds;
    if (typeof length_s === "number" && length_s > 0) {
      length.add(String(length_s), seconds(length_s));
      report.fill("duration_seconds", seconds(length_s), "the PC uses each engine's nearest length");
    } else if (length_s !== undefined) report.skip("duration_seconds", "not a length in seconds");
    for (const [key, box] of Object.entries(words)) {
      if (typeof wanted[key] !== "string") continue;
      const [text, why] = cut(wanted[key], box.input.maxLength);
      box.replace(text);
      report.fill(key, "", why || `used for all ${many} clips`);
    }
    if (wanted.frame !== undefined) {
      if (start.set(wanted.frame)) report.fill("frame", wanted.frame === SHARPEST ? "sharpest near the end" : "last frame");
      else report.skip("frame", "not a hand-off this sheet offers");
    }
    for (const [key, why] of SKIPPED) if (wanted[key] !== undefined) report.skip(key, why);
    report.helpers(helpers.set(wanted));
    showNote();
    Object.values(words).forEach((box) => box.fit());
  };
  const fit = () => Object.values(words).forEach((box) => box.fit());
  const fields = [words.motion.node, words.prompt.node, helped(words.negative.node, "video.workflow.negative"), negativeNote(items), note, helped(field("Start from", start.node), "video.continue.start_from"), helped(field("Length to add", length.node), "video.workflow.frame_count"), helped(helpers.node, "video.helpers")];
  const hooks = { values: held, apply, shown: fit, ask, context: { batch: many, lines } };
  frame(null, "continue_clip", `Continue ${many} clips`, fields.filter(Boolean), read, { motion: (value) => words.motion.set(value) }, hooks);
}
