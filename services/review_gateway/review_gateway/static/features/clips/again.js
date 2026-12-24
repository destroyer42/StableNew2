// The Again with changes sheet (PHONE-CONTROL W5): the clip's own picture and the settings used with the changes asked for. A
// recipe fills it (RECIPES-3 RC-4: any length, and what was not applied is said).

import { recipesEditable } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import {
  chipRow, cleanLine, confirmation, count, engines, field, helperCatalog, negativeBox, negativeIgnored, negativeNote, presets, put, ready, seedControl, selectBox, SHORT,
  variantPicker, variesHelpers, wordsInput, MOTION_MAX, withoutOver,
} from "./form.js";
import { againEngine, negativeLine, takesOn } from "./again_engine.js";
import { helperVariants } from "./helper_variants.js";
import { helperPicker } from "./helpers.js";
import { cut, seconds } from "../../core/applied.js";

const TEXT_LIMITS = { motion: MOTION_MAX, prompt: 2000, negative: 2000 };

export function againSheet(item, frame) {
  const offered = presets(engines()[0]);
  const preset = selectBox("Motion preset", [["", "As it was"], ...offered]);
  const length = chipRow("Length", () => {});
  length.fill([["", "As it was"], ...SHORT]);
  const step = chipRow("Motion", () => {});
  step.fill([["", "As it was"], ["more_motion", "More motion"], ["less_motion", "Less motion"]]);
  const motion = wordsInput("Motion words", "Empty: as it was", TEXT_LIMITS.motion, false, true);
  const prompt = wordsInput("Prompt", "Empty: as it was", TEXT_LIMITS.prompt, true);
  const negative = negativeBox("Empty: as it was");
  const seed = seedControl("Seed", true, () => {});
  const total = el("p", { class: "muted", text: count(1) });
  const attest = confirmation();
  // The source clip's workflow must take helpers; the PC says which do, and what this clip ran.
  const catalog = helperCatalog();
  const was = item.info?.helpers?.length ? item.info.helpers : null;
  const takes = Boolean(was || catalog?.workflows.includes(item.info?.model_name));
  // PHONE-REDO-ENGINE: the helpers follow the engine that will run.
  const engine = againEngine(item, (id) => follow(id));
  const helpers = helperPicker(takes || engine ? catalog : null, { keep: true, was });
  if (!takes) helpers.show(false);
  const choices = (key) => (key === "preset" ? offered : SHORT.map(([value, text]) => [Number(value), text]));
  const tries = variantPicker(
    [
      ["preset", "Motion preset"],
      ["duration_seconds", "Length"],
      ["motion", "Motion words"],
      ["prompt", "Prompt"],
      ["seed", "Seed"],
    ],
    choices,
    () => (total.textContent = count(tries?.key() ? Math.max(tries.values().length, 1) : 1)),
    (takes || engine) && catalog ? helperVariants(helpers, catalog) : null,
  );
  tries.offer(takes && engines().some(variesHelpers));
  const ignored = engine && negativeLine(negativeIgnored([item]));
  function follow(id) {
    const now = takesOn(id, takes);
    helpers.show(now);
    tries.offer(now && engines().some(variesHelpers));
    ignored.show(id);
  }
  helpers.node?.addEventListener("change", () => tries.sync());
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
    if (step.value() && (preset.value || tries.key() === "preset")) {
      return { problem: "Choose a motion preset or a motion step, not both." };
    }
    const problem = engine?.problem();
    if (problem) return { problem };
    return ready({ ...values(), ...engine?.settings(), ...helpers.settings(tries.key() === "helper_1") }, tries, attest, motion);
  };
  const held = () => withoutOver(recipesEditable() ? { ...values(), ...engine?.held(), ...helpers.all() } : values(), ["motion", motion]);

  // RC-4: what the recipe holds and this sheet can use is set, the rest is named in ``report``.
  const words = (wanted, report) => {
    for (const [key, box] of [["motion", motion], ["prompt", prompt], ["negative", negative]]) {
      if (typeof wanted[key] !== "string") continue;
      if (!box) report.skip(key, "this PC's form has no negative prompt");
      else {
        const [text, note] = key === "motion" ? [wanted[key], ""] : cut(wanted[key], TEXT_LIMITS[key]);
        box.value = text;
        box.recount?.();
        report.fill(key, "", note);
      }
    }
  };
  const apply = (wanted, report, suggested = false) => {
    if (engine) engine.apply(wanted, report);
    else {
      if (wanted.workflow_id !== undefined) report.skip("workflow_id", "this clip keeps its own engine");
      if (wanted.smooth !== undefined) report.skip("smooth", "this form has no such setting");
    }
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
    words(wanted, report);
    const asked = seed.set(wanted.seed);
    if (asked?.why) report.skip("seed", asked.why);
    else if (asked) report.fill("seed", asked.shown);
    report.helpers(suggested ? helpers.suggest(wanted) : helpers.set(wanted));
    tries.sync();
  };
  const fields = [
    el("p", { class: "muted", text: "Starts from this clip's own picture and the settings used." }),
    engine?.node,
    helped(field("Motion preset", preset), "video.motion_preset"),
    helped(field("Motion", step.node), "video.again.motion_step"),
    helped(field("Length", length.node), "video.length"),
    field("Motion words", motion),
    field("Prompt", prompt),
    negative && helped(field("Negative prompt", negative, ignored ? ignored.line : negativeNote([item])), "video.negative_prompt"),
    field("Seed", ...seed.nodes),
    helped(helpers.node, "video.helpers"),
    tries.node,
    attest.node,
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
  frame(item, "rerun_clip", "Again with changes", fields, read, attest, suggested, { values: held, apply, shown: () => engine?.start() });
}
