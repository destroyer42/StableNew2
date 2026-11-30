// REVIEW-LANES 3.9 (LANES-I): a job's stage versions of one picture (txt2img → ADetailer → upscale) reviewed together.
// The group opens straight in compare, final on the right; with three or four members a member strip, on the view
// toggles' own line, picks the earlier version on the left. Keep this, Keep both, Keep final and Neither sit in the
// action row the triage's Delete, Favorite and Keep have, so the picture keeps the room it has today.

import { el, toast } from "../../core/dom.js";
import { groupChoices, memberHeld, membersOf, stageLabels } from "../../core/groups.js";
import { holdLists, keepMembers } from "../../core/lanefree.js";
import { reviewLists } from "../../core/lists.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { currentTriage } from "../../core/store.js";
import { comparePictures, holdChoices, showCompare } from "./compare.js";

const BY = "compare";
const TOASTS = { final: "Kept the final", this: "Kept this one", both: "Kept both", neither: "Neither kept" };

export function renderStageGroup(context) {
  const { item, step, rerender, showStatus, doubleTaps, openViewer, chips } = context;
  const members = membersOf(item);
  const labels = stageLabels(item);
  const last = members.length - 1;
  let left = last - 1; // the version just before the final
  const caption = (index) => (index === last ? `${labels[index]} (final)` : labels[index]);
  const sides = [
    [caption(left), members[left]],
    [caption(last), members[last]],
  ];
  const choice = (className, text, label, how) =>
    el("button", { type: "button", class: className, text, "aria-label": label, onclick: () => decideGroup(context, how, left) });
  const keepThis = choice("keep", "Keep this", `Keep ${labels[left]}`, "this");
  const choices = [
    choice("delete", "Neither", "Neither", "neither"),
    keepThis,
    choice("keep", members.length === 2 ? "Keep both" : "Keep all", members.length === 2 ? "Keep both" : "Keep all", "both"),
    choice("keep", "Keep final", "Keep final", "final"),
    choice("favorite", "★", "Keep final as favorite", "favorite"),
  ];
  const allow = holdChoices(item, choices);
  const onSwipe = (gesture) => decideGroup(context, { keep: "final", delete: "neither", favorite: "favorite" }[gesture], left);
  const { stage, toggles, setLeft } = comparePictures({ sides, chips, doubleTaps, openViewer, rerender, allow, onSwipe });
  // The member strip: only the earlier versions, since the final is always on the right.
  const strip = members.length > 2 ? members.slice(0, last).map((member, index) => stripButton(index)) : [];
  function stripButton(index) {
    return el("button", {
      type: "button",
      class: "member",
      text: labels[index],
      "aria-pressed": String(index === left),
      onclick: () => {
        left = index;
        setLeft(caption(index), members[index]);
        keepThis.setAttribute("aria-label", `Keep ${labels[index]}`);
        strip.forEach((button, i) => button.setAttribute("aria-pressed", String(i === left)));
      },
    });
  }
  const [info] = slots.render("item.info", { item });
  stage.append(info);
  const divided = strip.length ? [el("span", { class: "member-gap", "aria-hidden": "true" }), ...strip] : [];
  showCompare({ item, step, showStatus, stage, toggles, strip: divided, choices, info, actionsClass: "stage-actions" });
}

// One group decision: a decision for every member, Keeps first, under one Undo; then the chips of the group.
function decideGroup({ item, advance, showChips }, how, left, confirmed = false) {
  const triage = currentTriage();
  if (!triage || Date.now() < triage.lockedUntil) return;
  if (!triage.ready) return toast("Still loading");
  const favorite = how === "favorite";
  const kind = favorite ? "final" : how;
  // LANE-FREE: a final held in a lane stays in it when the final is kept.
  const hold = holdLists();
  const final = membersOf(item).at(-1);
  const keep = hold && kind === "final" && memberHeld(final) ? keepMembers(hold, final) : {};
  const choices = groupChoices(item, kind, { left, favorite, keep });
  const dropped = choices.filter((choice) => choice[1] === "delete").map(([member]) => member);
  // Setting an earlier version aside is not a Delete the owner has to be warned about; Neither is.
  const warning = kind === "neither" && !confirmed && slots.claim("delete.warn", { items: dropped });
  if (warning) return warning.confirm(() => decideGroup({ item, advance, showChips }, how, left, true));
  const keys = decideUndoably(choices, BY);
  const lists = reviewLists();
  if (lists && showChips) {
    const targets = choices.map(([member, verdict, chosen, , extra], i) => ({
      item: member,
      key: keys[i],
      kept: verdict === "keep",
      favorite: chosen,
      pair: extra.pair,
    }));
    showChips(item, kind === "neither" ? "delete" : "keep", favorite, targets, lists, keep.lane);
  }
  if (navigator.vibrate) navigator.vibrate(15);
  toast(favorite ? "★ Kept the final" : TOASTS[kind]);
  advance();
}
