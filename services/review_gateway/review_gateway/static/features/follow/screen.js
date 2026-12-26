// The Follow a movement screen (design 5.1): the start picture takes at least three quarters of the height under the
// header with the movement looping in a corner inset; row 1 is the movements, row 2 the few things that can be changed
// (line up, length, words, seed, variants; for a clip, which frame starts), and "Check with the PC" asks for its
// summary. Choices are kept on the phone until the owner is done; nothing is sent before that.

import { refreshSection } from "../../core/catalog.js";
import { helped } from "../../core/controls.js";
import { closeSheet, el, show, sheet } from "../../core/dom.js";
import { draftId, dropDraft, keepText } from "../../core/drafts.js";
import { checkButton } from "../../core/flow.js";
import { mediaElement, shownTime, soundButtonFor, startsItself } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { finishingControls } from "../../core/finishing.js";
import { tickBox } from "../../core/parts.js";
import { askFollow } from "./ask.js";
import { ALIGN, MAX_VARIANTS, NAME, SETTING, chosenSetting, draft, engine, find, finishingOffered, keep, lengths, motionUrl, movements, plain, request, secondsText, settingOffered, variantProblem } from "./model.js";
import { pickStart } from "./pick.js";
import { settingSheet } from "./setting.js";

const WORDS_MAX = 2000;
const CLEAN = /[\u0000-\u001f\u007f]+/g;
const button = (text, onclick, attrs = {}) => el("button", { type: "button", text, onclick, ...attrs });
const still = () => !startsItself() || matchMedia("(prefers-reduced-motion: reduce)").matches;

// From a picture or clip (``item``), or from a movement (no start picture yet: the screen offers some).
export function openFollow({ item = null, movement = "" }) {
  const from = location.hash.startsWith("#/follow") ? draft().from : location.hash;
  keep({ item: item ? plain(item) : null, movement: movement || draft().movement, from });
  location.hash = "#/follow";
}

export const returnTo = () => draft().from || "#/create";

// A sheet of chips: one is chosen (or, with ``many``, several).
function choose(title, entries, current, pick) {
  sheet(
    el("h2", { text: title }),
    el(
      "div",
      { class: "chips", role: "group", "aria-label": title },
      entries.map(([value, text]) => button(text, () => (closeSheet(), pick(value)), { "aria-pressed": String(value === current) })),
    ),
    el("div", { class: "sheet-actions" }, [button("Close", closeSheet)]),
  );
}

function wordsSheet(held, done) {
  const input = el("textarea", { rows: "4", maxlength: String(WORDS_MAX), "aria-label": "Appearance words", placeholder: engine()?.default_prompt || "" });
  input.value = held.words;
  sheet(
    el("h2", { text: "Appearance words" }),
    el("p", { class: "muted", text: "How the picture should look while it moves. Empty: the default, shown on the summary." }),
    keepText(draftId(held.item, "follow-words"), { words: input }).line,
    input,
    el("div", { class: "sheet-actions" }, [
      button("Close", closeSheet),
      button("Done", () => (dropDraft(draftId(held.item, "follow-words")), closeSheet(), done(input.value.replace(CLEAN, " ").trim().slice(0, WORDS_MAX))), { class: "primary" }),
    ]),
  );
}

function seedSheet(held, done) {
  const input = el("input", { type: "text", inputmode: "numeric", pattern: "[0-9]*", maxlength: "10", "aria-label": "Seed", placeholder: "Empty: a new one", autocomplete: "off" });
  input.value = held.seed === null ? "" : String(held.seed);
  sheet(
    el("h2", { text: "Seed" }),
    el("p", { class: "muted", text: "The same seed with the same choices gives the same clip. Empty: a new seed each time." }),
    input,
    el("div", { class: "sheet-actions" }, [
      button("Close", closeSheet),
      button("Done", () => (closeSheet(), done(/^[0-9]{1,10}$/.test(input.value.trim()) ? Number(input.value.trim()) : null)), { class: "primary" }),
    ]),
  );
}

// The passes the PC's Finish fold offers, at its defaults; only what differs from them is sent.
function finishingSheet(held, done) {
  const smooth = tickBox("Smooth playback");
  smooth.input.checked = held.finishing.smooth !== false;
  const finishing = finishingControls(null, { chosen: held.finishing });
  sheet(
    el("h2", { text: "Finishing" }),
    el("div", { hook: "follow.finishing-boxes" }, [smooth.node, ...finishing.nodes]),
    el("div", { class: "sheet-actions" }, [
      button("Close", closeSheet),
      button("Done", () => {
        const on = smooth.input.checked;
        closeSheet();
        done({ ...finishing.settings(on), ...(on ? {} : { smooth: false }) });
      }, { class: "primary", hook: "follow.finishing-done" }),
    ]),
  );
}

// Try two ways of lining up, or two to four movements, in one group.
function variantsSheet(held, done) {
  const picked = new Set(held.varied.length ? held.varied : [held.movement]);
  const list = el("div", { class: "chips follow-varied", role: "group", "aria-label": "Movements to try" });
  const error = el("p", { class: "error", role: "alert" });
  const drawList = () =>
    list.replaceChildren(
      ...movements().map((movement) =>
        button(movement.name, () => {
          if (!picked.delete(movement.id) && picked.size < MAX_VARIANTS) picked.add(movement.id);
          drawList();
        }, { "aria-pressed": String(picked.has(movement.id)) }),
      ),
    );
  drawList();
  const set = (vary, varied = []) => (closeSheet(), done({ vary, varied }));
  sheet(
    el("h2", { text: "Try variations" }),
    el("div", { class: "chips", role: "group", "aria-label": "Variations" }, [
      button("None", () => set(""), { "aria-pressed": String(held.vary === "") }),
      button("Fit and not lined up", () => set("align"), { "aria-pressed": String(held.vary === "align"), hook: "follow.vary-align" }),
    ]),
    el("p", { class: "muted", text: `Or choose 2 to ${MAX_VARIANTS} movements:` }),
    list,
    error,
    el("div", { class: "sheet-actions" }, [
      button("Close", closeSheet),
      button("Try these movements", () => {
        if (picked.size < 2) return void (error.textContent = `Choose 2 to ${MAX_VARIANTS} movements to try.`);
        set("motion_asset", [...picked]);
      }, { class: "primary" }),
    ]),
  );
}

function inset(movement) {
  const preview = motionUrl(movement?.preview);
  const poster = motionUrl(movement?.poster);
  if (preview && !still()) {
    const video = el("video", { class: "follow-inset", src: preview, loop: "", playsinline: "", autoplay: "", preload: "auto", "aria-label": "The movement" });
    if (poster) video.setAttribute("poster", poster);
    video.muted = true;
    return video;
  }
  return poster ? el("img", { class: "follow-inset", src: poster, alt: "The movement", draggable: "false" }) : null;
}

function screen(view) {
  let held = draft();
  const item = held.item;
  const clip = item.kind === "video";
  const start = mediaElement(item);
  if (clip) start.removeAttribute("autoplay");
  const stage = el("div", { class: "stage" }, [start, soundButtonFor(item, start)]);
  const movementRow = el("div", { class: "follow-movements", role: "group", "aria-label": "Movement" });
  const controls = el("div", { class: "follow-controls", role: "group", "aria-label": "Options" });
  const error = el("p", { class: "error follow-error", role: "alert" });
  const change = (changes) => {
    keep(changes);
    held = draft();
    draw();
  };
  const marked = (id) => (held.vary === "motion_asset" ? held.varied.includes(id) : held.movement === id);

  function draw() {
    stage.querySelector(".follow-inset")?.remove();
    const shown = inset(find(held.movement));
    if (shown) stage.append(shown);
    movementRow.replaceChildren(
      ...movements().map((movement) => {
        const poster = motionUrl(movement.poster);
        const node = button("", () => change({ movement: movement.id, ...(held.vary === "motion_asset" ? { vary: "", varied: [] } : {}) }), {
          class: "follow-movement",
          "aria-pressed": String(marked(movement.id)),
          "aria-label": movement.name,
        });
        node.append(...[poster ? el("img", { src: poster, alt: "", draggable: "false" }) : null, el("span", { text: movement.name })].filter(Boolean));
        return node;
      }),
    );
    const fixed = lengths().map((seconds) => [seconds, secondsText(seconds)]);
    controls.replaceChildren(
      ...[
        clip ? helped(button(held.frame === "at" ? "Start: this frame" : "Start: last frame", () => change({ frame: held.frame === "at" ? "last" : "at" })), "motion.frame") : null,
        helped(
          held.vary === "align"
            ? button("Line up: both", () => variantsSheet(held, change))
            : button(`Line up: ${held.align === "fit" ? "fit" : "off"}`, () =>
                choose("Line up", Object.entries(ALIGN), held.align, (align) => change({ align })),
              ),
          "motion.align",
        ),
        helped(
          button(held.seconds ? `Length: ${secondsText(held.seconds)}` : "Length: whole", () =>
            choose("Length", [[0, "Whole movement"], ...fixed], held.seconds, (seconds) => change({ seconds })),
          ),
          "motion.length",
        ),
        settingOffered()
          ? helped(button(held.setting ? "Setting ✓" : "Setting", () => settingSheet(held.setting, (setting) => change({ setting })), { hook: "follow.setting" }), "motion.setting")
          : null,
        button(held.words ? "Words ✓" : "Words", () => wordsSheet(held, (words) => change({ words }))),
        button(held.seed === null ? "Seed" : `Seed ${held.seed}`, () => seedSheet(held, (seed) => change({ seed }))),
        finishingOffered()
          ? helped(
              button(Object.keys(held.finishing).length ? "Finishing ✓" : "Finishing", () => finishingSheet(held, (finishing) => change({ finishing })), { hook: "follow.finishing" }),
              "motion.finishing",
            )
          : null,
        button(held.vary ? "Variations ✓" : "Variations", () => variantsSheet(held, change), { hook: "follow.variations" }),
      ].filter(Boolean),
    );
  }

  const check = checkButton(() => {
    error.textContent = variantProblem(held);
    if (error.textContent) return;
    if (clip) start.pause();
    askFollow(item, request(held, clip ? shownTime(start) : 0), () => closeSheet(), Boolean(chosenSetting(held)));
  });
  const node = el("div", { class: "triage follow" }, [stage, error, movementRow, controls, el("div", { class: "actions follow-actions" }, [check])]);
  show("Follow a movement", true, node);
  draw();
}

const nothing = (text) => show("Follow a movement", true, el("p", { class: "muted", text }));

export async function showFollow(view) {
  await loadScopes();
  if (!view.alive()) return;
  if (!canQueue()) return nothing("This phone may not queue work on the PC.");
  await Promise.all([refreshSection(NAME), refreshSection("motions"), refreshSection("settings"), refreshSection(SETTING)]);
  if (!view.alive()) return;
  if (!engine()) return nothing("The PC does not offer Follow a movement yet.");
  if (!movements().length) return nothing("There are no movements yet. Harvest one from a clip first.");
  if (!find(draft().movement)) keep({ movement: movements()[0].id });
  if (!draft().item) return pickStart(view, (item) => (keep({ item: plain(item) }), showFollow(view)));
  screen(view);
}
