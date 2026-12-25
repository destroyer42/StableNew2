// BATCH-CONTINUE: Again with changes for many clips. The same fields as one clip's (again.js) without "Try variants":
// each clip starts from its own picture and the settings used, and what is changed here is changed for all of them (an empty box
// leaves each clip's own). The PC checks every clip; one it cannot repeat is named and the others go on.

import { recipesEditable } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { field, selectBox } from "../../core/parts.js";
import { chipRow, cleanLine, engines, helperCatalog, negativeBox, negativeIgnored, negativeNote, presets, put, seedControl, SETTINGS_VERSION, SHORT, wordsInput, MOTION_MAX, withoutOver } from "./form.js";
import { againBatchEngine, negativeLine, takesOn } from "./again_engine.js";
import { helperPicker, takesHelpers } from "./helpers.js";
import { cut, seconds } from "../../core/applied.js";

const TEXT_LIMITS = { motion: MOTION_MAX, prompt: 2000, negative: 2000 };
const EACH = "Empty: each clip's own";

export function againBatchSheet(items, frame, ask, lines) {
  const many = items.length;
  const offered = presets(engines()[0]);
  const preset = selectBox("Motion preset", [["", "As it was"], ...offered]);
  const length = chipRow("Length", () => {});
  length.fill([["", "As it was"], ...SHORT]);
  const step = chipRow("Motion", () => {});
  step.fill([["", "As it was"], ["more_motion", "More motion"], ["less_motion", "Less motion"]]);
  const motion = wordsInput("Motion words", EACH, TEXT_LIMITS.motion, false, true);
  const prompt = wordsInput("Prompt", EACH, TEXT_LIMITS.prompt, true);
  const negative = negativeBox(EACH);
  const seed = seedControl("Seed", true, () => {});
  const catalog = helperCatalog();
  const takes = Boolean(catalog && items.every(takesHelpers(catalog)));
  const engine = againBatchEngine(items, (id) => {
    helpers.show(takesOn(id, takes));
    ignored.show(id);
  });
  const helpers = helperPicker(takes || engine ? catalog : null, { keep: true, was: null });
  if (!takes) helpers.show(false);
  const ignored = engine && negativeLine(negativeIgnored(items));
  const total = el("p", { class: "muted", text: `${many} clips · one group · runs after queued work` });

  const values = () => {
    const settings = {};
    put(settings, "preset", preset.value);
    put(settings, "duration_seconds", length.value() ? Number(length.value()) : undefined);
    put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    if (negative) put(settings, "negative", cleanLine(negative.value));
    put(settings, "seed", seed.read());
    if (step.value()) settings[step.value()] = true;
    return settings;
  };
  const read = () => {
    // The PC refuses the two together; say which is in the way before asking.
    if (step.value() && preset.value) return { problem: "Choose a motion preset or a motion step, not both." };
    if (motion.problem()) return { problem: motion.problem() };
    const problem = engine?.problem();
    if (problem) return { problem };
    const settings = { ...values(), ...engine?.settings(), ...helpers.settings() };
    return { params: Object.keys(settings).length ? { settings, settings_version: SETTINGS_VERSION } : {} };
  };
  const held = () => withoutOver(recipesEditable() ? { ...values(), ...engine?.held(), ...helpers.all() } : values(), ["motion", motion]);

  const apply = (wanted, report) => {
    if (engine) engine.apply(wanted, report);
    else if (wanted.workflow_id !== undefined) report.skip("workflow_id", "each clip keeps its own engine");
    if (!engine && wanted.smooth !== undefined) report.skip("smooth", "this form has no such setting");
    if (wanted.frame !== undefined) report.skip("frame", "this form has no start frame");
    if (wanted.preset !== undefined) {
      if (typeof wanted.preset === "string" && [...preset.options].some((option) => option.value === wanted.preset)) {
        preset.value = wanted.preset;
        report.fill("preset", preset.selectedOptions[0]?.text);
      } else report.skip("preset", `motion preset “${wanted.preset}” is not offered on this PC`);
    }
    if (typeof wanted.duration_seconds === "number" && wanted.duration_seconds > 0) {
      length.add(String(wanted.duration_seconds), seconds(wanted.duration_seconds));
      report.fill("duration_seconds", seconds(wanted.duration_seconds), "the PC uses the engine's nearest length");
    } else if (wanted.duration_seconds !== undefined) report.skip("duration_seconds", "not a length in seconds");
    for (const key of ["more_motion", "less_motion"]) {
      if (wanted[key] !== true) continue;
      if (typeof wanted.preset === "string") report.skip(key, "this form takes a motion preset or a step, not both");
      else {
        step.set(key);
        report.fill(key, "one step");
      }
    }
    for (const [key, box] of [["motion", motion], ["prompt", prompt], ["negative", negative]]) {
      if (typeof wanted[key] !== "string") continue;
      if (!box) report.skip(key, "this PC's form has no negative prompt");
      else {
        const [text, note] = key === "motion" ? [wanted[key], ""] : cut(wanted[key], TEXT_LIMITS[key]);
        box.value = text;
        box.recount?.();
        report.fill(key, "", note || `used for all ${many} clips`);
      }
    }
    const given = seed.set(wanted.seed);
    if (given?.why) report.skip("seed", given.why);
    else if (given) report.fill("seed", given.shown, seed.read() === undefined ? "" : `the same for all ${many} clips`);
    report.helpers(helpers.set(wanted));
  };
  const fields = [
    el("p", { class: "muted", text: `Each of the ${many} clips starts from its own picture and the settings used. What you change here is changed for all of them.` }),
    ...(engine?.nodes || []),
    helped(field("Motion preset", preset), "video.motion_preset"),
    helped(field("Motion", step.node), "video.again.motion_step"),
    helped(field("Length", length.node), "video.workflow.frame_count"),
    field("Motion words", motion),
    field("Prompt", prompt),
    negative && helped(field("Negative prompt", negative, ignored ? ignored.line : negativeNote(items)), "video.workflow.negative"),
    field("Seed", ...seed.nodes, el("p", { class: "muted", text: "New: each clip its own new seed. Same: each clip keeps its own. A number: that seed for all." })),
    helped(helpers.node, "video.helpers"),
    total,
  ].filter(Boolean);
  const suggested = {
    preset: (value) => {
      if ([...preset.options].some((option) => option.value === value)) preset.value = value;
    },
    motion: (value) => {
      motion.value = value;
      motion.recount();
    },
    prompt: (value) => (prompt.value = value),
  };
  const hooks = { values: held, apply, ask, context: { batch: many, lines } };
  frame(null, "rerun_clip", `Again with changes: ${many} clips`, fields, read, suggested, hooks);
}
