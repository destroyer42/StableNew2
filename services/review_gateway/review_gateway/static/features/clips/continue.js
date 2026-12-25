// The Continue sheet (CONT-EDIT): the motion words, the clip's scene and negative prompts, which frame to continue
// from, and the length. On opening, an untouched "prepare" asks the PC for the clip's own words; its answer fills the
// boxes without overwriting anything typed, and a box left as filled sends nothing. An older PC answers without them,
// and the sheet is then the one box of what happens next. RECIPES-2: with a PC that takes them, the sheet also
// chooses helper LoRAs, and a recipe holds every field.

import { idempotencyKey } from "../../core/api.js";
import { sendRequest, waitFor } from "../../core/ask.js";
import { recipesEditable, refusalText, section } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { mediaPath, shownTime } from "../../core/media.js";
import { field, selectBox } from "../../core/parts.js";
import { kindPicker } from "./continue_motion.js";
import { endEngines, endPicker } from "./endpicture.js";
import { chipRow, cleanLine, negativeNote, SETTINGS_VERSION, SHORT } from "./form.js";
import { helperPicker } from "./helpers.js";
import { cut, seconds } from "../../core/applied.js";

const ONE_BOX = 200; // an older PC takes the words only as the request's text, at most this long
export const MOTION_MAX = 1000;
export const WORDS_MAX = 4000;
export const SHARPEST = "sharpest";
const CUT = "Too long to edit here; leaving it keeps all of it.";
// What a recipe may hold that this sheet has no control for (the desktop's Continue form has some of them).
export const SKIPPED = [
  ["workflow_id", "a continuation keeps the clip's own engine"],
  ["preset", "this sheet has no motion preset"],
  ["seed", "a continuation always uses a new seed"],
  ["smooth", "the phone's continuation always smooths the joined clip"],
  ["more_motion", "only Again with changes moves the movement by a step"],
  ["less_motion", "only Again with changes moves the movement by a step"],
];

// A multi-line box that grows with its text, so none of it scrolls out of sight inside the box.
export function growing(label, heading, placeholder, max, counted = false) {
  const input = el("textarea", {
    "aria-label": label,
    class: "clip-words",
    placeholder,
    maxlength: String(max),
    autocomplete: "off",
    rows: "3",
  });
  const note = el("p", { class: "muted" });
  note.hidden = !counted;
  const fit = () => {
    if (counted && !input.readOnly) note.textContent = `${input.value.length} / ${input.maxLength}`;
    if (!input.isConnected) return;
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight + 2}px`;
  };
  input.addEventListener("input", fit);
  const set = (value) => {
    if (input.readOnly) return;
    input.value = String(value).slice(0, input.maxLength);
    fit();
  };
  // The PC's own words, into a box nobody has typed in.
  const own = (value, cut) => {
    if (input.value) return;
    input.value = value;
    if (cut) {
      input.readOnly = true;
      note.textContent = CUT;
      note.hidden = false;
    }
  };
  // A recipe's words replace whatever the box holds, a prompt too long to edit included.
  const replace = (value) => {
    if (input.readOnly) {
      input.readOnly = false;
      note.hidden = !counted;
      note.textContent = "";
    }
    set(value);
  };
  return { input, set, own, replace, fit, node: field(heading, input, note) };
}

// The clip behind the sheet, paused: the moment on screen and a small picture of it, or null.
function onScreen(item) {
  const prefix = `${mediaPath(item)}/`;
  const video = [...document.querySelectorAll("video")].find((v) => v.getAttribute("src")?.startsWith(prefix));
  if (!video) return null;
  video.pause();
  const time = shownTime(video);
  if (!(time > 0)) return null;
  let picture = null;
  if (video.videoWidth) {
    picture = el("canvas", { class: "clip-still", role: "img", "aria-label": "This frame" });
    picture.width = 160;
    picture.height = Math.round((160 * video.videoHeight) / video.videoWidth);
    picture.getContext("2d").drawImage(video, 0, 0, picture.width, picture.height);
  }
  return { time, picture };
}

export function continueSheet(item, frame) {
  const seen = onScreen(item);
  const words = {
    motion: growing("Motion", "Motion · what happens next", "she sits down", MOTION_MAX, true),
    prompt: growing("Scene prompt", "Scene prompt", "Empty: the clip's own", WORDS_MAX),
    negative: growing("Negative prompt", "Negative prompt", "Empty: the clip's own", WORDS_MAX),
  };
  words.negative.input.dataset.hook = "clips.negative";
  const start = chipRow("Start from", () => {});
  start.fill([
    [SHARPEST, "Sharpest near end"],
    ["last", "Last frame"],
    ...(seen ? [["at", `This frame (${seen.time.toFixed(1)} s)`]] : []),
  ]);
  const length = chipRow("Length", () => {});
  length.fill([["", "The clip's own"], ...SHORT]);
  // The source clip's workflow must take helpers; the PC says which do, and what this clip ran.
  const catalog = recipesEditable() ? section("engines")?.body?.helper_loras : null;
  const was = item.info?.helpers?.length ? item.info.helpers : null;
  const helpers = helperPicker(was || catalog?.workflows.includes(item.info?.model_name) ? catalog : null, { keep: true, was });
  // STORY-MIX-2: a motion-driven take has its own length and runs without helpers.
  const extras = el("div", { hook: "clips.continue-extras" }, [helped(field("Length to add", length.node), "video.workflow.frame_count"), helped(helpers.node, "video.helpers")].filter(Boolean));
  // PHONE-END-PICTURE: a clip of its own from the chosen frame to a picture. Nothing is shown without such an engine.
  const ends = item ? endEngines() : [];
  const ending = selectBox(t("clips.end_from_continue"), [["", t("clips.end_no")], ...ends.map((engine) => [engine.id, engine.label])]);
  ending.dataset.hook = "clips.end-engine";
  const end = endPicker();
  const endNote = el("p", { class: "muted", text: t("clips.end_engine_note") });
  const endRow = el("div", { hook: "clips.continue-end" }, [helped(field(t("clips.end_from_continue"), ending, endNote), "video.workflow.end_anchor"), end.node]);
  let driven = false; // a motion-driven take ends where its movement does
  const noEffect = el("div", {}, [negativeNote([item])]); // follows the end engine once one is picked
  const fitEnd = () => {
    endRow.hidden = !ends.length || driven;
    endNote.hidden = !ending.value;
    end.show(!endRow.hidden && Boolean(ending.value));
    noEffect.replaceChildren(...[negativeNote([item], endRow.hidden ? "" : ending.value)].filter(Boolean));
    if (helpers.node) helpers.node.hidden = Boolean(ending.value) && !endRow.hidden;
  };
  const kind = kindPicker((motion) => {
    extras.hidden = driven = motion;
    fitEnd();
  });
  ending.addEventListener("change", fitEnd);
  let needsAnswer = ""; // why nothing can be asked before the PC's own words are here
  const status = el("p", { class: "muted", role: "status", text: "Asking the PC for this clip's prompts…" });
  const more = el("div", {}, [words.prompt.node, helped(words.negative.node, "video.workflow.negative"), noEffect, helped(field("Start from", start.node, seen?.picture), "video.continue.start_from")]);
  more.hidden = true;
  // The PC's words once it answered; null while asking or when it could not say, false for an older PC.
  let own = null;
  let cutOff = false; // the sheet was closed before the PC answered: a form shown again asks again

  const fit = () => Object.values(words).forEach((box) => box.fit());
  const tell = (text) => (status.textContent = text);
  const older = () => {
    own = false;
    words.motion.input.maxLength = ONE_BOX;
    words.motion.fit();
    tell("What happens next? Your words replace the clip's motion words and the scene stays. Leave it empty to keep the clip's own prompt.");
  };
  const filled = (descriptors) => {
    const found = Object.fromEntries((descriptors || []).map((each) => [each.key, each]));
    if (typeof found.prompt?.value !== "string") return false;
    own = {};
    for (const [key, box] of Object.entries(words)) {
      own[key] = found[key]?.value || "";
      box.own(own[key], found[key]?.cut);
    }
    more.hidden = false;
    status.hidden = true;
    kind.offer(found);
    fit();
    return true;
  };
  const askForWords = async () => {
    const alive = () => Boolean(document.getElementById("sheet"));
    try {
      const { record_id: recordId } = await sendRequest({
        library_id: item.library_id,
        sha256: item.sha256,
        action: "continue_clip",
        params: { step: "prepare" },
        idempotency_key: idempotencyKey(),
      });
      const answer = await waitFor(recordId, alive);
      if (!answer) return void (cutOff = true);
      if (answer.state === "pending") return tell("The PC has not answered, so this clip's prompts are not shown.");
      if (filled(answer.receipt?.settings?.settings)) return;
      if (answer.state === "applied") older();
      else tell(`Not possible: ${refusalText(answer)}`);
    } catch {
      tell("This clip's prompts could not be read from the PC.");
    }
  };

  const asParams = (settings) =>
    Object.keys(settings).length ? { settings, settings_version: SETTINGS_VERSION } : {};
  const asked = () => (length.value() ? { duration_seconds: Number(length.value()) } : {});
  const chosenEnd = () => (ends.length && !endRow.hidden ? ending.value : "");
  const read = () => {
    const toPicture = chosenEnd() ? end.settings() : { settings: {} };
    if (toPicture.problem) return toPicture;
    const extra = chosenEnd() ? { workflow_id: chosenEnd(), ...toPicture.settings } : helpers.settings();
    if (own === null && needsAnswer) return { problem: needsAnswer };
    if (!own) {
      const text = cleanLine(words.motion.input.value);
      if (text.length > ONE_BOX) {
        return { problem: `Wait for the PC's answer, or shorten the motion words to ${ONE_BOX} characters.` };
      }
      return { params: { ...(text ? { text } : {}), ...asParams({ ...asked(), ...extra }) } };
    }
    const movement = kind.settings();
    if (movement.problem) return movement;
    const settings = kind.motion() ? movement.settings : { ...asked(), ...extra };
    for (const [key, box] of Object.entries(words)) {
      const now = cleanLine(box.input.value);
      if (!box.input.readOnly && now !== cleanLine(own[key])) settings[key] = now;
    }
    if (start.value() !== SHARPEST) settings.frame = start.value();
    if (start.value() === "at") settings.frame_s = Math.round(seen.time * 1000) / 1000;
    return { params: asParams(settings) };
  };
  // What a recipe holds: every field as it stands (not a prompt shown cut, and not the moment on screen).
  const held = () => {
    if (!recipesEditable()) return kind.motion() ? {} : asked();
    const found = kind.motion() ? {} : { ...asked(), ...helpers.all() };
    for (const [key, box] of Object.entries(words)) {
      const now = cleanLine(box.input.value);
      if (now && !box.input.readOnly) found[key] = now;
    }
    if (start.value() !== "at") found.frame = start.value();
    return found;
  };
  // RC-4: any length (one more chip, which the PC moves to the engine's nearest), what is cut or not applied is said.
  const apply = (wanted, report, suggested = false) => {
    const asked = wanted.duration_seconds;
    if (typeof asked === "number" && asked > 0) {
      length.add(String(asked), seconds(asked));
      report.fill("duration_seconds", seconds(asked), "the PC uses the engine's nearest length");
    } else if (asked !== undefined) report.skip("duration_seconds", "not a length in seconds");
    for (const [key, box] of Object.entries(words)) {
      if (typeof wanted[key] !== "string") continue;
      if (suggested && own === false && key !== "motion") {
        report.skip(key, t("clips.motion_only"));
        continue;
      }
      const [text, note] = cut(wanted[key], box.input.maxLength);
      box.replace(text);
      // Before the PC answers, only the motion words can travel on their own (as the request's text).
      if (!suggested) needsAnswer = "Wait for the PC's answer: the recipe's prompts need it.";
      else if (key !== "motion") needsAnswer = t("clips.wait_suggested");
      report.fill(key, "", note);
    }
    if (wanted.frame !== undefined) {
      if (start.set(wanted.frame)) report.fill("frame", wanted.frame === SHARPEST ? "sharpest near the end" : "last frame");
      else report.skip("frame", "not a hand-off this sheet offers");
    }
    for (const [key, why] of SKIPPED) if (wanted[key] !== undefined) report.skip(key, why);
    report.helpers(suggested ? helpers.suggest(wanted) : helpers.set(wanted));
    if (own === null && needsAnswer) more.hidden = false;
    fit();
  };
  // MOTION-PROMPTS: a picked motion idea fills what happens next.
  const fill = { motion: (value) => words.motion.set(value) };
  const fields = [kind.node, words.motion.node, status, more, extras, endRow];
  frame(item, "continue_clip", "Continue clip", fields, read, fill, { values: held, apply, shown: () => (fit(), cutOff && ((cutOff = false), askForWords())) });
  fitEnd();
  askForWords();
}
