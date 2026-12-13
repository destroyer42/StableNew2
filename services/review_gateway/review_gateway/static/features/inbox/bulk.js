// "Keep the rest" and "Delete this run": one ordinary decision per item, never for one already sent for rework. A stage
// group (LANES-I) is one of them: Keep keeps its final and sets the others aside, Delete deletes every member; only
// members still to review are decided. Both act on the whole run, so what is not read yet is read first (PHONE-UX-22).

import { closeSheet, el, sheet, toast } from "../../core/dom.js";
import { groupChoices, isHeld, isStageGroup, memberNeedsReview, membersOf, unitDecision } from "../../core/groups.js";
import { t } from "../../core/labels.js";
import { decideUndoably } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { itemsOf, loadRun, needsReview } from "../../core/store.js";
import { typed, viewState } from "../../core/view.js";

// A stage group by its unit decision (LANES-I): kept when any member is.
const isKept = (item) => unitDecision(item)?.verdict === "keep" && item.state !== "refused";
const isDeleted = (item) => unitDecision(item)?.verdict === "delete" && item.state !== "refused";
// LANE-FREE: an item waiting in a lane is not swept up with the rest of its run.
const deletable = (item) => !isKept(item) && !isDeleted(item) && !isHeld(item) && item.state !== "rework";

// PHONE-UX-06: the whole batch is held under one Undo, and nothing is sent until the hold ends.
function decideAll(items, verdict, redraw) {
  const choices = items.flatMap((item) => {
    if (isStageGroup(item)) {
      const members = groupChoices(item, verdict === "keep" ? "final" : "neither");
      return members.filter(([member]) => memberNeedsReview(member));
    }
    const tags = item.decision ? item.decision.tags : [];
    return [[item, verdict, false, verdict === "keep" ? tags : tags.filter((tag) => tag !== "needs_fix")]];
  });
  if (choices.length) decideUndoably(choices, "batch");
  toast(t(verdict === "keep" ? "inbox.kept" : "inbox.deleted", { n: items.length }));
  redraw();
}

function confirmDeleteRun(items, redraw) {
  const kept = items.filter(isKept).length;
  const reworked = items.filter((item) => item.state === "rework").length;
  const held = items.filter(isHeld).length;
  const stay = [
    kept ? t("inbox.kept", { n: kept }) : "",
    reworked ? t("inbox.in_rework", { n: reworked }) : "",
    held ? t("inbox.in_lanes", { n: held }) : "",
  ]
    .filter(Boolean)
    .join(t("core.and"));
  const targets = items.filter(deletable);
  const hidden = targets.length - typed(targets, items, viewState()).length; // GALLERY-VIEW: the whole run goes, so say it
  const warnings = slots.ask("delete.warn", { items: targets.flatMap(membersOf) }).filter(Boolean);
  sheet(
    el("h2", { text: t("inbox.delete_question", { n: targets.length }), hook: "inbox.delete-title" }),
    el("p", { text: `${t("inbox.delete_archive")}${stay ? t("inbox.stay", { list: stay }) : ""}`, hook: "inbox.delete-text" }),
    ...(hidden ? [el("p", { class: "hidden-too", hook: "inbox.hidden-too", text: t(hidden === 1 ? "inbox.hidden_one" : "inbox.hidden_many", { n: hidden }) })] : []),
    ...warnings.map((warning) => el("p", { text: warning.text })),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: t("core.cancel"), onclick: closeSheet, hook: "inbox.delete-cancel" }),
      el("button", {
        type: "button",
        class: "kit-button kit-delete",
        text: t("inbox.delete_button", { n: targets.length }),
        hook: "inbox.delete-confirm",
        onclick: () => {
          closeSheet();
          decideAll(targets, "delete", redraw);
        },
      }),
    ]),
  );
}

// The bar over a grid. ``keepable`` is what waits among what is shown, ``counts`` the run's (core/store.js), ``here``
// whether the grid is still the screen, ``redraw`` draws it again, ``filtered`` says a type filter narrows what shows.
// Null when there is nothing to do.
export function bulkBar(runId, { items, keepable, counts, here, redraw, filtered }) {
  if (!counts.more && !items.some(needsReview) && !items.some(deletable)) return null;
  const readWhole = async () => {
    try {
      await loadRun(runId);
    } catch (error) {
      console.warn("the whole run", error);
      toast(t("core.unreachable"));
      return false;
    }
    return here();
  };
  // Unfiltered, "the rest" is the whole run's, read or not; filtered, it is what shows.
  const unread = counts.more && !filtered;
  const keeping = unread ? counts.todo : keepable.length;
  // The number on the button is what is kept, or nothing is.
  const keep = async () => {
    if (!unread) return decideAll(keepable, "keep", redraw);
    if (!(await readWhole())) return;
    const rest = itemsOf(runId).filter(needsReview);
    if (rest.length === keeping) return decideAll(rest, "keep", redraw);
    redraw();
    toast(t("inbox.run_changed"));
  };
  const remove = async () => {
    if (counts.more && !(await readWhole())) return;
    confirmDeleteRun(itemsOf(runId), redraw);
  };
  return el("div", { class: "tools bulk" }, [
    keeping ? el("button", { type: "button", text: t("inbox.keep_rest", { n: keeping }), onclick: keep, hook: "inbox.keep-rest" }) : null,
    el("span", { class: "grow" }),
    counts.more || items.some(deletable) ? el("button", { type: "button", text: t("inbox.delete_run"), onclick: remove, hook: "inbox.delete-run" }) : null,
  ]);
}
