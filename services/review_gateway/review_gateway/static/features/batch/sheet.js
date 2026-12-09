// PHONE-BATCH PB-3a: Do ▾ > Fix face, Fix hands and Fix both. Each entry says how many of the selected pictures it
// applies to; choosing one opens ONE settings sheet drawn from the PC's descriptors (the settings section, kept on the
// phone), where every field you leave alone stays as each picture has it, then hands the pictures to the loop.

import { actionLabel, settingsFor } from "../../core/catalog.js";
import { remember, remembered, settingFields } from "../../core/controls.js";
import { closeSheet, el, sheet } from "../../core/dom.js";
import { allClips } from "../../core/select.js";
import { batchOffer, queuedAlready, runFixes } from "./loop.js";

const UNSET = "As each picture has it";
const ORDER = ["fix_face", "fix_hands", "fix_both"];
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// Clips are not pictures, a model the PC says cannot take this fix is not asked, and a picture already waiting for
// this fix is not asked twice. Each picture is counted out once, in that order.
export function sort(items, action) {
  const clips = items.filter((item) => item.kind !== "image");
  const pictures = items.filter((item) => item.kind === "image");
  const cannot = pictures.filter((item) => item.unavailable?.actions?.includes(action));
  const rest = pictures.filter((item) => !cannot.includes(item));
  const waiting = rest.filter((item) => queuedAlready(item, action));
  return { clips, cannot, waiting, use: rest.filter((item) => !waiting.includes(item)) };
}

export const whyLess = ({ clips, cannot, waiting }) =>
  [
    clips.length ? `${clips.length} ${clips.length === 1 ? "is a clip" : "are clips"}` : "",
    cannot.length ? `${cannot.length} ${cannot.length === 1 ? "model" : "models"} can't` : "",
    waiting.length ? `${waiting.length} already waiting` : "",
  ]
    .filter(Boolean)
    .join(" · ");

// ``batch``: the shared reference of a step-through ({id, offset, count}), else each sheet is its own batch.
export function openFixSheet(action, items, done, batch) {
  const label = actionLabel(action);
  const heading = (count) => `${label}: ${plural(count, "picture")}`;
  const adjust = settingFields(settingsFor(action, []), remembered(action), {
    unset: UNSET,
    reset: () => remember(action, {}),
    context: { action },
  });
  const go = () => {
    const settings = adjust ? adjust.read() : {};
    if (adjust) remember(action, settings);
    runFixes({
      name: label,
      heading,
      entries: items.map((item) => ({ item, action })),
      settings: () => settings,
      recipe: adjust ? adjust.recipe() : null,
      finished: done,
      back: () => openFixSheet(action, items, done, batch),
      ...(batch ? { batch } : {}),
      deferrable: true,
      mark: true,
    });
  };
  sheet(
    el("h2", { text: heading(items.length) }),
    el("p", { class: "muted", text: `The same settings for all ${items.length} pictures. A field you leave alone stays as each picture has it.` }),
    adjust && adjust.node,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Cancel", onclick: closeSheet }),
      el("button", { type: "button", class: "primary", text: "Ask the PC", onclick: go }),
    ]),
  );
}

// The select.actions contribution: one entry for each fix this PC takes a batch of.
export function fixEntries({ items }) {
  const offer = batchOffer();
  if (!offer || allClips(items)) return []; // only pictures are fixed: a selection of clips is not offered them
  return ORDER.filter((action) => offer.actions.includes(action)).map((action) => {
    const found = sort(items, action);
    return {
      label: actionLabel(action),
      applies: found.use.length,
      note: whyLess(found),
      run: ({ done }) => openFixSheet(action, found.use, done),
    };
  });
}
