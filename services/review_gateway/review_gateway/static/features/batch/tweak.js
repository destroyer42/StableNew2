// PHONE-BATCH PB-3b: Do ▾ > Tweak prompt for pictures whose prompts differ. The phone sends EDITS (replace, remove, add,
// add to the negative prompt), never a prompt: the PC applies them to each picture's own recorded prompt, so each keeps
// what is its own. N prepares go through the same loop as the fixes; the summary lists every picture with the words it
// gains and loses and what its prompt becomes, and Queue sends one confirm for each row left ticked.

import { actionLabel, refusalText } from "../../core/catalog.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { batchId, dropDraft, keepText } from "../../core/drafts.js";
import { checkButton, goButton, outcomeName, stepLine } from "../../core/flow.js";
import { mediaUrl } from "../../core/media.js";
import { allClips } from "../../core/select.js";
import { batchOffer, runFixes } from "./loop.js";

const ACTION = "prompt_edit";
const plural = (count, word, many = `${word}s`) => `${count} ${count === 1 ? word : many}`;
const button = (text, onclick, primary = false) => el("button", { type: "button", text, onclick, ...(primary ? { class: "primary" } : {}) });

// [key, label, example, longest]: the PC's own bounds (src/app/phone_control/prompt_batch.py EDIT_LIMITS).
const FIELDS = [
  ["replace_from", "Replace", "blurry", 200],
  ["replace_to", "with", "sharp", 200],
  ["remove", "Remove (whole terms)", "extra fingers, watermark", 1000],
  ["add", "Add at the end", "golden hour, sharp eyes", 1000],
  ["negative_add", "Add to the negative prompt", "lowres", 1000],
];
const MODES = [
  ["", "Each picture's best"],
  ["regenerate", "Regenerate: a new picture, same seed"],
  ["rework", "Rework: img2img of this picture"],
];

// The PC's closed codes, in the words of this action (a picture the edit does nothing to, or cannot be made).
const REFUSALS = {
  no_change: "No change: the words are already there, or were not found.",
  prompt_required: "Not possible: every word of its prompt would go.",
  setting_invalid: "Not possible: the new prompt would be too long, or has a tag that names a file.",
  recipe_not_variable: "Not possible: it cannot be regenerated (its seed was not recorded, or it was made from another picture).",
  setting_unknown: "Update the PC app: it does not take this yet.",
};
const refusal = (answer) => REFUSALS[answer.receipt?.detail] || refusalText(answer);

// Where a picture's own words are kept: counted out are clips, which have no prompt to edit.
function note(items) {
  const clips = items.filter((item) => item.kind !== "image").length;
  return clips ? `${clips} ${clips === 1 ? "is a clip" : "are clips"}` : "";
}

// --- the sheet of words -------------------------------------------------------------------------------------------------

export function openTweakSheet(items, done, kept = {}) {
  const heading = (count) => `Add words: ${plural(count, "picture")}`;
  const inputs = {};
  const rows = FIELDS.map(([key, label, example, longest]) => {
    inputs[key] = el("input", { maxlength: String(longest), placeholder: example, autocomplete: "off", "data-edit": key });
    inputs[key].value = kept[key] || "";
    return el("label", { class: "prompt-field" }, [el("span", { text: label }), inputs[key]]);
  });
  const mode = el("select", { "aria-label": "How", "data-edit": "mode" }, MODES.map(([id, text]) => el("option", { value: id, text })));
  mode.value = kept.mode || "";
  const error = el("p", { class: "error", role: "alert" });
  const draft = batchId("tweak", items);
  const typed = keepText(draft, inputs, { base: Object.fromEntries(FIELDS.map(([key]) => [key, ""])) });

  const read = () => ({ ...Object.fromEntries(FIELDS.map(([key]) => [key, inputs[key].value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim()])), mode: mode.value });
  const problem = (words) => {
    if (!FIELDS.some(([key]) => words[key])) return "Type at least one change.";
    if (words.replace_to && !words.replace_from) return "Replace needs the words to find.";
    if (words.replace_from.includes(",")) return "Replace takes one word or phrase, no commas.";
    return "";
  };
  const go = () => {
    const words = read();
    error.textContent = problem(words);
    if (error.textContent) return;
    const edits = Object.fromEntries(FIELDS.map(([key]) => [key, words[key]]).filter(([, text]) => text));
    const settings = { ...edits, ...(words.mode ? { mode: words.mode } : {}) };
    runFixes({
      name: "Add words",
      heading,
      entries: items.map((item) => ({ item, action: ACTION })),
      settings: () => settings,
      finished: (...args) => (dropDraft(draft), done(...args)),
      back: () => openTweakSheet(items, done, words),
      deferrable: true,
      again: true,
      unit: ["tweak", "tweaks"],
      arrival: `They arrive together as one group, "Tweaked prompts · ${plural(items.length, "picture")}", in the inbox.`,
      refusal,
      review: (found) => review(found, () => openTweakSheet(items, done, words)),
    });
  };
  sheet(
    el("h2", { text: heading(items.length) }),
    typed.line,
    el("p", { class: "muted", text: "The PC applies these words to each picture's own prompt, so pictures with different prompts each keep theirs. Order: replace, remove, add." }),
    ...rows,
    el("label", { class: "prompt-field" }, [el("span", { text: "How" }), mode]),
    el("p", { class: "muted", text: "Each picture's best: a new picture with the same seed where its history allows, else a rework." }),
    error,
    el("div", { class: "sheet-actions" }, [button("Close", closeSheet), checkButton(go)]),
  );
}

// --- the summary: one row for each picture -----------------------------------------------------------------------------------

const modeOf = (found) => found.settings?.settings?.find((one) => one.key === "mode")?.default;
const previewOf = (found, key) => found.settings?.settings?.find((one) => one.key === key)?.preview || "";

// "+ sharp eyes  − blurry", the words the picture gains and loses (the PC's term diff, as a prompt edit shows it).
function words(found) {
  return (found.summary.changes || [])
    .filter((change) => /^(positive|negative)/.test(change.key))
    .map((change) => {
      const where = change.label === "Negative prompt" ? "negative " : "";
      if (change.to === "removed") return `− ${where}${change.from}`;
      return change.from ? `${where}${change.from} → ${change.to}` : `+ ${where}${change.to}`;
    })
    .join("  ");
}

// "6 new pictures, same seed · 3 reworks"
function counts(ready) {
  const made = ready.filter((found) => modeOf(found) !== "rework").length;
  const reworks = ready.length - made;
  return [made ? `${plural(made, "new picture")}, same seed` : "", reworks ? plural(reworks, "rework") : ""].filter(Boolean).join(" · ");
}

function row(found, position, onTick) {
  const box = el("input", { type: "checkbox", "aria-label": `Include picture ${position + 1}` });
  box.checked = true;
  box.addEventListener("change", () => onTick(box.checked));
  const full = el("div", { class: "tweak-full", hidden: "" }, [
    el("p", { class: "muted", text: "Prompt" }),
    el("p", { text: previewOf(found, "positive") }),
    (found.summary.changes || []).some((change) => change.key.startsWith("negative"))
      ? el("div", {}, [el("p", { class: "muted", text: "Negative prompt" }), el("p", { text: previewOf(found, "negative") })])
      : null,
  ]);
  const more = button("▸ full prompt", () => {
    full.hidden = !full.hidden;
    more.textContent = full.hidden ? "▸ full prompt" : "▾ full prompt";
  });
  more.className = "tweak-more";
  const notes = found.notes || [];
  return el("div", { class: "tweak-row" }, [
    box,
    el("img", { src: mediaUrl(found.item, "thumb"), alt: "" }),
    el("div", { class: "tweak-text" }, [
      el("span", { class: "tweak-words", text: words(found) || "No words changed" }),
      notes.length ? el("span", { class: "muted tweak-notes", text: ` (${notes.join("; ")})` }) : null,
      more,
      full,
    ]),
  ]);
}

function review({ ready, failed, queue }, edit) {
  const ticked = new Set(ready);
  const go = goButton("", () => queue([...ticked]));
  const showCount = () => {
    go.textContent = outcomeName({ job_count: ticked.size });
    go.disabled = ticked.size === 0;
  };
  showCount();
  const rows = ready.map((found, position) =>
    row(found, position, (on) => {
      if (on) ticked.add(found);
      else ticked.delete(found);
      showCount();
    }),
  );
  sheet(
    stepLine(1, { outcome: outcomeName({ job_count: ready.length }) }),
    el("h2", { text: `Edit ${plural(ready.length, "prompt")}` }),
    ready.length ? el("p", { class: "lane-combined", text: counts(ready) }) : null,
    ...rows,
    failed.length ? el("p", { class: "error", text: `${plural(failed.length, "picture")} cannot be edited:` }) : null,
    ...failed.map((found) =>
      el("div", { class: "lane-item" }, [
        el("img", { src: mediaUrl(found.item, "thumb"), alt: "" }),
        el("span", { class: "lane-item-text", text: found.failed }),
      ]),
    ),
    el("div", { class: "sheet-actions" }, [button("Edit words", edit), button("Close", closeSheet), go]),
  );
}

// The select.actions contribution: Tweak prompt, once this PC says it takes it.
export function tweakEntries({ items }) {
  if (!batchOffer()?.actions?.includes(ACTION) || allClips(items)) return [];
  const pictures = items.filter((item) => item.kind === "image");
  return [{ label: actionLabel("prompt_tweak"), applies: pictures.length, note: note(items), run: ({ done }) => openTweakSheet(pictures, done) }];
}
