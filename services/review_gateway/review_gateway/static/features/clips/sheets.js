// The three clip sheets (PHONE-CONTROL W5): Make a clip, Continue a clip and Again with changes. The engines, their
// lengths and presets are the PC's "engines" section; the PC checks every value again.

import { bus } from "../../core/bus.js";
import { recipesEditable, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { batchId, draftId, dropDraft, heldDraft } from "../../core/drafts.js";
import { t } from "../../core/labels.js";
import { slots } from "../../core/slots.js";
import { againSheet } from "./again.js";
import { againBatchSheet } from "./again_batch.js";
import { askBatch } from "./batch.js";
import { cameraPicker } from "./camera.js";
import { queueClips } from "./clipbatch.js";
import { continueSheet } from "./continue.js";
import { continueBatchSheet } from "./continue_batch.js";
import { endPicker, endsOnPicture } from "./endpicture.js";
import { filePicker } from "./files.js";
import { frame } from "./frame.js";
import { finishingControls } from "../../core/finishing.js";
import { field, selectBox, tickBox } from "../../core/parts.js";
import {
  chipRow, cleanLine, count, engines, helperCatalog, ltxLoraCatalog, negativeBox, presets, put, ready, seedControl,
  variantPicker, variesHelpers, wordsInput, withTime, MOTION_MAX, withoutOver,
} from "./form.js";
import { helperVariants } from "./helper_variants.js";
import { helperPicker } from "./helpers.js";
import { ltxLoraPicker } from "./ltx_lora.js";
import { motionLines } from "./lines.js";
import { moreSettings } from "./more.js";
import { cut, nearest, seconds } from "../../core/applied.js";

const frameSeconds = (engine, index) => engine.length.presets_frames[index] / engine.length.fps;
const lengthText = (engine, index) => withTime(`${engine.length.presets_s[index].toFixed(1)} s`, engine.length.times?.[index]);

// ``batch``: the pictures of "Make clips" (PB-2), and then there is no ``item``. The sheet has the same fields, with no
// "Try variants" and no "Follow a movement"; the PC checks every picture and says which it skipped.
function makeSheet(item, batch = null, done = () => {}) {
  const many = batch ? batch.length : 0;
  const all = batch ? engines().filter((engine) => !endsOnPicture(engine)) : engines(); // an end picture belongs to one clip
  const standard = all.find((engine) => engine.recommended) || all[0];
  const picker = selectBox("Engine", []);
  const showAll = tickBox("Show experimental");
  picker.dataset.hook = "clips.engine";
  showAll.input.dataset.hook = "clips.show-experimental";
  const chosen = () => all.find((engine) => engine.id === picker.value) || standard;
  const warnings = el("div", {});
  const line = el("p", { class: "muted" });
  const total = el("p", { class: "muted", hook: "clips.total" });
  const length = chipRow("Length", () => refresh());
  const preset = selectBox("Motion preset", presets(standard));
  const motion = wordsInput("Motion words", "she waves at the camera", MOTION_MAX, false, true);
  motion.dataset.hook = "clips.motion-words";
  const prompt = wordsInput("Prompt", batch ? "Empty: each picture's own prompt" : "Empty: the picture's own prompt", 2000, true);
  const promptNote = el("p", { class: "muted", role: "status" });
  const showPromptNote = () => {
    promptNote.textContent = cleanLine(prompt.value) ? `The same prompt for all ${many} pictures.` : "Empty: each picture's own prompt.";
  };
  prompt.addEventListener("input", showPromptNote);
  showPromptNote();
  const negative = negativeBox("Empty: the engine's own");
  // An engine that samples at CFG 1 (its "supports" says "no_negative") ignores the box: said, and the box is off.
  const negativeNote = el("p", { class: "muted", role: "status", hook: "clips.negative-no-effect" });
  const seed = seedControl("Seed", false, () => {});
  const smooth = tickBox("Smooth playback");
  smooth.input.checked = true; // on unless turned off; only the "off" is sent
  smooth.input.dataset.hook = "clips.smooth";
  const finishing = finishingControls(); // VIDEO-13-CONTROLS: method, factor, upscale, deflicker (asked, not saved in recipes)
  const files = filePicker(); // VIDEO-10A-PHONE: the drag video and mask, only for an engine that asks for them
  const end = endPicker(); // PHONE-END-PICTURE: only for a start and end image engine
  const camera = cameraPicker(); // UNI3C-MORE-MOVES: only for the camera engine
  const helpers = helperPicker(helperCatalog());
  const ltxLora = ltxLoraPicker(ltxLoraCatalog());
  const noHelpers = el("p", { class: "muted", role: "status", text: "No helpers: not every chosen engine takes them." });
  const listed = () => all.filter((engine) => showAll.input.checked || !engine.needs_show_experimental);
  const choices = (key) => {
    if (key === "workflow_id") return listed().filter((engine) => !endsOnPicture(engine)).map((engine) => [engine.id, engine.label]);
    if (key === "preset") return presets(chosen());
    if (key === "smooth") return [[true, "On"], [false, "Off"]];
    return chosen().length.presets_frames.map((_, index) => [frameSeconds(chosen(), index), lengthText(chosen(), index)]);
  };
  const tries = batch
    ? { node: null, key: () => "", values: () => [], rebuild: () => {}, offer: () => {}, sync: () => {} } // OD-B2: no variants across many pictures
    : variantPicker(
        [
          ["workflow_id", "Engine"],
          ["duration_seconds", "Length"],
          ["preset", "Motion preset"],
          ["motion", "Motion words"],
          ["prompt", "Prompt"],
          ["seed", "Seed"],
          ["smooth", "Smooth playback"],
        ],
        choices,
        () => refresh(),
        helperCatalog() && helperVariants(helpers, helperCatalog()),
      );

  let more = null; // the "More settings" fold, drawn with the fields below
  const fillEngines = () => {
    const kept = picker.value || standard.id;
    picker.replaceChildren(
      ...listed().map((engine) =>
        el("option", { value: engine.id, text: engine.experimental ? `${engine.label} ⚠` : engine.label }),
      ),
    );
    picker.value = listed().some((engine) => engine.id === kept) ? kept : standard.id;
  };
  function refresh() {
    const engine = chosen();
    const { length: lengths } = engine;
    length.fill([
      ["", `Default (${withTime(`${lengths.default_s.toFixed(1)} s`, lengths.default_time)})`],
      ...lengths.presets_frames.map((_, index) => [String(index), lengthText(engine, index)]),
    ]);
    const index = length.value();
    const frames = index === "" ? lengths.default_frames : lengths.presets_frames[Number(index)];
    line.textContent = `${(frames / lengths.fps).toFixed(1)} s · ${frames} frames at ${lengths.fps} fps`;
    const ignored = Boolean(negative) && Boolean(engine.supports?.includes("no_negative"));
    negativeNote.textContent = ignored ? "No effect on this engine" : "";
    negativeNote.hidden = !ignored;
    if (negative) negative.disabled = ignored;
    warnings.replaceChildren(...engine.warnings.map((text) => el("p", { class: "muted", text: `⚠ ${text}` })));
    const running = tries.key() === "workflow_id" ? tries.values().map((id) => all.find((e) => e.id === id)) : [engine];
    // Every clip of a group carries the same helpers, so every engine that would run must take them.
    const taking = (running.length ? running : [engine]).filter((candidate) => candidate?.helpers).length;
    const allTake = taking === (running.length || 1);
    helpers.show(allTake, running.length ? running : [engine]); // a new clip's default helpers come with them
    ltxLora.show((running.length ? running : [engine]).every((candidate) => candidate?.ltx_lora));
    files.show(engine);
    camera.show(engine);
    const ends = endsOnPicture(engine);
    end.show(ends);
    for (const box of [preset, motion]) box.disabled = ends; // the PC's start and end form has neither
    if (!batch) prompt.placeholder = ends ? t("clips.end_prompt_empty") : "Empty: the picture's own prompt";
    tries.offer(allTake && variesHelpers(engine));
    tries.sync();
    noHelpers.hidden = allTake || !taking || tries.key() !== "workflow_id";
    total.textContent = count(batch ? many : tries.key() ? Math.max(tries.values().length, 1) : 1);
    more?.count();
  }
  showAll.input.addEventListener("change", () => {
    fillEngines();
    if (tries.key() === "workflow_id") tries.rebuild();
    refresh();
  });
  picker.addEventListener("change", () => {
    if (tries.key() === "duration_seconds") tries.rebuild();
    refresh();
  });
  fillEngines();
  refresh();
  helpers.node?.addEventListener("change", () => tries.sync());

  const values = () => {
    const engine = chosen();
    const settings = {};
    put(settings, "workflow_id", engine.id === standard.id ? undefined : engine.id);
    const index = length.value();
    put(settings, "duration_seconds", index === "" ? undefined : frameSeconds(engine, Number(index)));
    put(settings, "preset", preset.disabled || preset.value === "none" ? undefined : preset.value);
    if (!motion.disabled) put(settings, "motion", cleanLine(motion.value));
    put(settings, "prompt", cleanLine(prompt.value));
    if (negative && !negative.disabled) put(settings, "negative", cleanLine(negative.value));
    put(settings, "seed", seed.read());
    if (!smooth.input.checked) settings.smooth = false;
    return settings;
  };
  // PHONE-BATCH-MOTION: only with a PC and gateway that take a line for each picture.
  const lines = batch && section("engines")?.body?.batch?.item_motion === true ? motionLines(batch, "make_video", "picture") : null;
  const read = () => {
    const filed = files.settings(chosen());
    if (filed.problem) return filed;
    const ending = end.settings();
    if (ending.problem) return ending;
    if (endsOnPicture(chosen()) && tries.key() === "workflow_id") return { problem: t("clips.end_no_engines") };
    const found = ready({ ...values(), ...filed.settings, ...camera.settings(), ...ending.settings, ...finishing.settings(smooth.input.checked), ...helpers.settings(tries.key() === "helper_1"), ...ltxLora.settings() }, tries, motion);
    const own = (lines?.entries() || []).map(({ item, words }) => ({ library_id: item.library_id, sha256: item.sha256, motion: words }));
    if (own.length && found.params) found.params.item_motion = own;
    return found;
  };
  // What a recipe holds: the settings left at their default too.
  // PHONE-END-PICTURE: a recipe is for any picture, so it names no engine that asks for an end picture.
  const held = () => {
    const all = allHeld();
    if (endsOnPicture(chosen())) delete all.workflow_id;
    return all;
  };
  const allHeld = () =>
    recipesEditable()
      ? withoutOver({ ...values(), workflow_id: chosen().id, preset: preset.value, smooth: smooth.input.checked, ...helpers.all(), ...ltxLora.all() }, ["motion", motion])
      : withoutOver(values(), ["motion", motion]);
  const offers = (select, value) => typeof value === "string" && [...select.options].some((option) => option.value === value);
  // A recipe's engine (shown even when it is experimental), length, preset, words, seed and smoothing.
  // RC-4: what the recipe holds and this sheet can use is set; ``report`` names the rest (the desktop's rule).
  const apply = (wanted, report, suggested = false) => {
    if (wanted.workflow_id !== undefined) {
      const engine = all.find((candidate) => candidate.id === wanted.workflow_id);
      if (!engine) report.skip("workflow_id", `engine “${wanted.workflow_id}” is not offered by this PC`);
      else {
        if (engine.needs_show_experimental) showAll.input.checked = true;
        fillEngines();
        picker.value = engine.id;
        report.fill("workflow_id", engine.label, engine.needs_show_experimental ? "Show experimental turned on" : "");
      }
    }
    refresh();
    const asked = wanted.duration_seconds;
    if (typeof asked === "number" && asked > 0) {
      const lengths = chosen().length.presets_frames.map((_, index) => frameSeconds(chosen(), index));
      const at = nearest(lengths, asked);
      length.set(String(at));
      report.fill("duration_seconds", seconds(lengths[at]), Math.abs(lengths[at] - asked) > 0.07 ? `moved from ${seconds(asked)} to the nearest length the engine offers` : "");
    } else if (asked !== undefined) report.skip("duration_seconds", "not a length in seconds");
    if (wanted.preset !== undefined) {
      if (offers(preset, wanted.preset)) {
        preset.value = wanted.preset;
        report.fill("preset", preset.selectedOptions[0]?.text);
      } else report.skip("preset", `motion preset “${wanted.preset}” is not offered on this PC`);
    }
    for (const [key, box, limit] of [["motion", motion, MOTION_MAX], ["prompt", prompt, 2000], ["negative", negative, 2000]]) {
      if (typeof wanted[key] !== "string") continue;
      if (!box) report.skip(key, "this PC's form has no negative prompt");
      else {
        const [text, note] = key === "motion" ? [wanted[key], ""] : cut(wanted[key], limit);
        box.value = text;
        box.recount?.();
        report.fill(key, "", note);
      }
    }
    showPromptNote();
    // RECIPES-3 G8: a recipe that does not name smoothing leaves the toggle as the operator set it.
    if (typeof wanted.smooth === "boolean") {
      smooth.input.checked = wanted.smooth;
      report.fill("smooth", wanted.smooth ? "on" : "off");
    } else if (wanted.smooth !== undefined) report.skip("smooth", "not on or off");
    const given = seed.set(wanted.seed);
    if (given?.why) report.skip("seed", given.why);
    // A batch keeps its own rule: a number is that seed for every clip, so a recipe's number is said to be.
    else if (given) report.fill("seed", given.shown, batch && seed.read() !== undefined ? `the same for all ${many} clips` : "");
    for (const key of ["frame", "more_motion", "less_motion"]) {
      if (wanted[key] !== undefined) report.skip(key, key === "frame" ? "this form has no start frame" : "only Again with changes moves the movement by a step");
    }
    refresh();
    report.helpers(suggested ? helpers.suggest(wanted) : helpers.set(wanted));
    ltxLora.apply(wanted, report, suggested);
    tries.sync();
    more.count();
  };
  // What the PC keeps under Advanced and Finish. The count is of the ones that differ from their default and would be sent.
  const moreChanged = () =>
    [
      showAll.input.checked,
      Boolean(negative) && !negative.disabled && Boolean(cleanLine(negative.value)),
      seed.read() !== undefined,
      Object.keys(helpers.settings()).length > 0,
      Object.keys(ltxLora.settings()).length > 0,
    ].filter(Boolean).length + Object.keys(finishing.settings(smooth.input.checked)).length;
  more = moreSettings(
    [
      helped(showAll.node, "video.engine.experimental"),
      negative && helped(field("Negative prompt", negative, negativeNote), "video.workflow.negative"),
      field("Seed", ...seed.nodes, ...(batch ? [el("p", { class: "muted", text: "New: each picture its own seed. A number: that seed for all." })] : [])),
      ...finishing.nodes,
      helped(helpers.node, "video.helpers"),
      helped(ltxLora.node, "video.ltx_lora"),
    ],
    moreChanged,
  );
  const fields = [
    ...(batch ? [] : slots.render("clip.modes", { item })), // PM-3: From words | Follow a movement
    helped(field("Engine", picker), "video.workflow"),
    ...slots.render("clip.engine", { item, engineId: () => chosen().id }), // PHONE-ENGINE: About this engine
    warnings,
    helped(field("Length", length.node, line), "video.workflow.frame_count"),
    helped(field("Motion preset", preset), "video.motion_preset"),
    field("Motion words", motion),
    field("Prompt", prompt, ...(batch ? [promptNote] : [])),
    helped(smooth.node, "video.smoothing"), // in view on the PC too
    files.node,
    helped(camera.node, "video.camera_move"),
    helped(end.node, "video.workflow.end_anchor"),
    more.node,
    ltxLora.note,
    noHelpers,
    tries.node,
    total,
  ].filter(Boolean);
  const choose = (select, value) => {
    if ([...select.options].some((option) => option.value === value)) select.value = value;
  };
  const suggested = {
    workflow_id: (value) => {
      choose(picker, value);
      refresh();
    },
    preset: (value) => choose(preset, value),
    motion: (value) => {
      motion.value = value;
      motion.recount();
    },
    prompt: (value) => {
      prompt.value = value;
      showPromptNote();
    },
    smooth: (value) => (smooth.input.checked = value === true),
  };
  if (batch) {
    const draft = batchId("make_video", batch);
    const queued = () => {
      dropDraft(draft);
      lines?.clear();
      done();
    };
    const hooks = { values: held, apply, ask: (params, back) => askBatch(batch, params, back, queued), context: { batch: many, lines }, draft };
    return frame(null, "clip_batch", `Make ${many} clips`, fields, read, suggested, hooks);
  }
  // What a recipe does not hold, but a refused request may ask for.
  const restore = (wanted, report) => {
    finishing.restore(wanted).forEach((key) => report.fill(key, ""));
    camera.restore(wanted, report);
    more.count();
  };
  frame(item, "make_video", "Make a clip", fields, read, suggested, { values: held, apply, restore, tries });
}

const SHEETS = { make_video: makeSheet, rerun_clip: (item) => againSheet(item, frame), continue_clip: (item) => continueSheet(item, frame) };

// AWE-11: a form that was changed and closed comes back as it was left (frame.js), with "Start over". ``asked``: a
// refused request, whose settings the new form starts with (PHONE-TRY-AGAIN-FORM).
export function openClipSheet(item, action, asked) {
  const id = draftId(item, action);
  if (asked) {
    dropDraft(id);
    SHEETS[action](item);
    return bus.emit("form:apply", { target: action, asked });
  }
  const again = heldDraft(id);
  const fresh = () => (dropDraft(id), SHEETS[action](item));
  return again ? again(fresh) : SHEETS[action](item);
}
export const openBatchSheet = (items, done) => makeSheet(null, items, done);

// BATCH-CONTINUE: Do ▾ → Continue / Again with changes on clips. The sheet's request is handed to the batch loop.
const CLIP_BATCH = {
  continue_clip: [continueBatchSheet, "Continue", "Each new clip appears in the inbox once it is published."],
  rerun_clip: [againBatchSheet, "Again with changes", "They arrive as one group."],
};
export function openClipBatch(items, action, done) {
  const [open, name, arrival] = CLIP_BATCH[action];
  const lines = motionLines(items, action, "clip"); // PHONE-BATCH-MOTION: no wire change, each clip is its own request
  const draft = batchId(action, items);
  const sent = (...args) => (dropDraft(draft), done(...args));
  const kept = (item, form, title, fields, read, fill, hooks) => frame(item, form, title, fields, read, fill, { ...hooks, draft });
  const ask = (params, back) =>
    queueClips({ items, action, done: sent, back, name, arrival, lines, found: { settings: params.settings, version: params.settings_version, recipe: params.recipe } });
  open(items, kept, ask, lines);
}
