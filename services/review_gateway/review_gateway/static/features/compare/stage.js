// REVIEW-LANES 3.9 (LANES-I): a job's stage versions of one picture (txt2img → ADetailer → upscale) reviewed together.
// The group opens straight in compare, final on the right; with three or four members a member strip, on the view
// toggles' own line, picks the earlier version on the left. PHONE-UX-09B: it is the shared item screen with four
// buttons, Neither | This, Both | Final; ★ Final is a chip in the tray, and a swipe only flips between the two.

import { el, toast } from "../../core/dom.js";
import { groupChoices, memberHeld, membersOf, stageLabels } from "../../core/groups.js";
import { buzz } from "../../core/haptic.js";
import { holdLists, keepMembers } from "../../core/lanefree.js";
import { t } from "../../core/labels.js";
import { reviewLists } from "../../core/lists.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { currentTriage } from "../../core/store.js";
import { layoutChoices } from "../../core/itemscreen.js";
import { comparePictures, holdChoices, showCompare } from "./compare.js";

const BY = "compare";
const TOASTS = { final: "Kept the final", this: "Kept this one", both: "Kept both", neither: "Neither kept" };

export function renderStageGroup(context) {
  const { item, screen, rerender, showStatus, doubleTaps, openViewer, chips } = context;
  const members = membersOf(item);
  const labels = stageLabels(item);
  const last = members.length - 1;
  let left = last - 1; // the version just before the final
  const caption = (index) => (index === last ? `${labels[index]} (final)` : labels[index]);
  const sides = [
    [caption(left), members[left]],
    [caption(last), members[last]],
  ];
  const choice = (className, text, label, how, hook) =>
    el("button", { type: "button", class: className, text, "aria-label": label, hook, onclick: () => decideGroup(context, how, left) });
  const two = members.length === 2;
  const neither = choice("delete", t("triage.compare.neither"), t("triage.compare.neither"), "neither", "stage.neither");
  const keepThis = choice("keep", t("triage.compare.this"), t("triage.compare.keep_named", { name: labels[left] }), "this", "stage.this");
  const both = choice("keep", t(two ? "triage.compare.both" : "triage.compare.all"), t(two ? "triage.compare.keep_both" : "triage.compare.keep_all"), "both", "stage.both");
  const final = choice("keep", t("triage.compare.final"), t("triage.compare.keep_final"), "final", "stage.final");
  // Favorite is a chip in the tray: one tap keeps the final as a favourite.
  const favorite = choice("favorite chip", t("triage.compare.favorite_final"), t("triage.compare.keep_final_favorite"), "favorite", "stage.favorite");
  const allow = holdChoices(item, [neither, keepThis, both, final, favorite]);
  const { stage, toggles, setLeft } = comparePictures({ sides, doubleTaps, openViewer, rerender, allow });
  // The member strip: only the earlier versions, since the final is always on the right.
  const strip = members.length > 2 ? members.slice(0, last).map((member, index) => stripButton(index)) : [];
  function stripButton(index) {
    return el("button", {
      type: "button",
      class: "member",
      text: labels[index],
      hook: "stage.member",
      "aria-pressed": String(index === left),
      onclick: () => {
        left = index;
        setLeft(caption(index), members[index]);
        keepThis.setAttribute("aria-label", t("triage.compare.keep_named", { name: labels[index] }));
        strip.forEach((button, i) => button.setAttribute("aria-pressed", String(i === left)));
      },
    });
  }
  const [info] = slots.render("item.info", { item });
  stage.append(info);
  const divided = strip.length ? [el("span", { class: "member-gap", "aria-hidden": "true" }), ...strip] : [];
  const choices = layoutChoices(neither, [keepThis, both], final);
  showCompare({ item, screen, showStatus, stage, toggles, strip: divided, extra: [favorite], choices, last: [chips()], info, kind: "pair-stage" });
}

// One group decision: a decision for every member, Keeps first, under one Undo; then the chips of the group.
function decideGroup({ item, advance, showChips }, how, left, confirmed = false) {
  const triage = currentTriage();
  if (!triage || Date.now() < triage.lockedUntil) return;
  if (!triage.ready) return toast("Still loading");
  const favorite = how === "favorite";
  const kind = favorite ? "final" : how;
  // LANE-FREE: each kept member stays in the lane it is in, with the reasons and note it was kept with.
  const hold = holdLists();
  const keep = hold ? (member) => keepMembers(hold, member) : {};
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
    const final = membersOf(item).at(-1);
    // The chip row writes one lane on every kept member, so it is given one only where the final alone is kept.
    const stays = kind === "final" && memberHeld(final) ? choices.find(([member]) => member === final)?.[4].lane : undefined;
    showChips(item, kind === "neither" ? "delete" : "keep", favorite, targets, lists, stays);
  }
  buzz();
  toast(favorite ? "★ Kept the final" : TOASTS[kind]);
  advance();
}
