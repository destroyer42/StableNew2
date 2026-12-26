// REVIEW-LANES 3.3: batch select in a run's grid. The long press, the taps and Do ▾ are the core's (core/select.js,
// PHONE-BATCH PB-1); here are what a grid chooses with and does: Delete ▾ and Keep ▾ open the same chips as one decision
// has, and "Apply to N" makes N ordinary decisions that one Undo takes back.

import { el, toast } from "../../core/dom.js";
import { batchId } from "../../core/drafts.js";
import { LABELS, t } from "../../core/labels.js";
import { finalOf, groupChoices, isHeld, isStageGroup, membersOf } from "../../core/groups.js";
import { defaultLane, holdLists, keepMembers, standing } from "../../core/lanefree.js";
import { decisionSheet, mediaOf } from "../../core/lists.js";
import { decideUndoably } from "../../core/outbox.js";
import { begin, doButton, isChosen, leave, pressable, selectTools, selecting as selectingIn, stepButton } from "../../core/select.js";
import { slots } from "../../core/slots.js";
import { key, needsReview } from "../../core/store.js";

const MAX_APPLY = 500; // an input bound per apply, not a quota (design 3.3)
const scope = (runId) => `inbox:${runId}`;

export const selecting = (runId) => selectingIn(scope(runId));
export const isSelected = (item) => isChosen(key(item));

// A tile's taps: in select mode they choose; a long press starts select mode. ``redraw`` draws the grid again.
export function selectable(node, runId, item, open, redraw) {
  pressable(node, { scope: scope(runId), key: key(item), open, redraw });
}

// The grid's Select button: select mode with nothing chosen yet, as on the Lanes screen. A long press starts it too.
export const startSelecting = (runId, redraw) => begin(scope(runId), undefined, redraw);

// PB-4: "Step through ›" over what the grid shows (its first 50), a stage group as its final; null when the PC offers nothing.
export const stepThrough = (shown) => stepButton(shown.map(finalOf), "grid");

// The header over a grid in select mode: ``shown`` is what the grid shows, in order.
export function selectHeader(shown) {
  return selectTools([
    [LABELS.inbox.select_all, () => shown.map(key), "inbox.select-all"],
    [LABELS.inbox.select_undecided, () => shown.filter(needsReview).map(key), "inbox.select-undecided"],
  ]);
}

// The bar under it: what to do with the selection. An item sent for rework is left as it is. ``shown`` is the grid in
// order, for Do ▾.
export function selectBar(items, redraw, shown) {
  const open = (verdict) => {
    const chosen = items.filter((item) => isSelected(item) && item.state !== "rework");
    if (!chosen.length) return toast(t("inbox.nothing_selected"));
    const warnings = verdict === "delete" ? slots.ask("delete.warn", { items: chosen.flatMap(membersOf) }).filter(Boolean) : [];
    // LANE-FREE: a Keep with no lane chosen leaves each item in the lane it is in.
    const hold = verdict === "keep" ? holdLists() : null;
    const elsewhere = (item) => {
      const { lane } = standing(hold, finalOf(item));
      return isHeld(item) || Boolean(lane && lane.id !== defaultLane(hold, item));
    };
    if (hold && chosen.some(elsewhere)) warnings.push({ text: t("inbox.lane_stays") });
    decisionSheet({
      verdict,
      media: [...new Set(chosen.map(mediaOf))],
      draft: batchId("why", chosen),
      count: chosen.length,
      max: MAX_APPLY,
      warnings: warnings.map((warning) => warning.text),
      apply: ({ tags, members }) => {
        // LANES-I: a stage group's Keep keeps its final (in the chosen lane) and sets the others aside; its Delete
        // deletes every member with the chosen reasons.
        const choices = chosen.flatMap((item) => {
          const favorite = verdict === "keep" && Boolean(item.decision?.favorite);
          // It stays in its lane unless one is chosen; reasons or a note chosen now replace the ones it was kept with.
          const stay = hold && verdict === "keep" ? keepMembers(hold, finalOf(item)) : {};
          const mine = { ...stay, ...Object.fromEntries(Object.entries(members).filter(([, value]) => value !== undefined)) };
          if (!isStageGroup(item)) return [[item, verdict, favorite, tags, mine]];
          const how = verdict === "keep" ? "final" : "neither";
          return groupChoices(item, how, { favorite, keep: mine, drop: verdict === "delete" ? members : {} }).map(
            (choice) => [...choice.slice(0, 3), choice[1] === verdict ? tags : [], choice[4]], // set aside: no tags
          );
        });
        decideUndoably(choices, "batch");
        toast(t(verdict === "keep" ? "inbox.kept" : "inbox.deleted", { n: chosen.length }));
        leave();
      },
    });
  };
  return el("div", { class: "selectbar" }, [
    el("button", { type: "button", class: "delete", text: t("inbox.delete_menu"), hook: "inbox.select-delete", onclick: () => open("delete") }),
    doButton(shown.filter(isSelected).map(finalOf), "grid"), // a stage group acts on its final
    el("button", { type: "button", class: "keep", text: t("inbox.keep_menu"), hook: "inbox.select-keep", onclick: () => open("keep") }),
  ]);
}
