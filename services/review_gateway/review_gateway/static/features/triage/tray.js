// PHONE-UX-07: what the decide screen's tray says about the item on screen: where it stands, in words, and either its
// lanes (with the PC's lists) or the six reason tags and its workflows (without them).

import { el, toast } from "../../core/dom.js";
import { groupDecided, isStageGroup, memberHeld, membersOf, wasRefused } from "../../core/groups.js";
import { LABELS, t } from "../../core/labels.js";
import { chooseLane, standing } from "../../core/lanefree.js";
import { TAGS, laneChips, laneText, mediaOf, quickReasons, reviewLists } from "../../core/lists.js";
import { NOT_SAVED } from "../../core/outbox.js";
import { slots } from "../../core/slots.js";
import { currentTriage } from "../../core/store.js";
import { REASONS } from "../../core/text.js";
import { PLACES, hasTools, openTools } from "./tools.js";

// "In Rework · not decided", and what became of the record; a hold that was not taken says why.
function heldText(member) {
  if (member.state === "refused" || member.state === "rejected") return `${t("triage.lane")}${progress(member)}`;
  const lists = reviewLists();
  const where = lists && member.decision.lane ? laneText(lists, member.decision.lane, mediaOf(member)) : t("triage.a_lane");
  return `${t("triage.in_lane", { where })}${member.state === "applied" ? "" : progress(member)}`;
}

export function statusText(item) {
  const held = membersOf(item).find(memberHeld);
  if (held) return heldText(held);
  // The rework does not hide that the decision before it was not taken.
  if (item.state === "rework") return `${t("triage.sent_for_rework")}${wasRefused(item) ? progress({ ...item, state: item.before }) : ""}`;
  if (isStageGroup(item)) {
    // LANES-I: a job's stage versions; the line says what the group decision kept, and the final's progress.
    const decided = groupDecided(item);
    if (!decided) return t("triage.which_to_keep");
    return `${decided}${progress(item)}`;
  }
  if (!item.decision) {
    if (item.original_missing) return t("triage.no_original");
    if (!item.compare) return t("triage.not_decided");
    return t(item.compare.desk ? "triage.reprocess_result" : item.kind === "video" ? "triage.take_result" : "triage.rework_result");
  }
  if (item.decision.verdict === "hold") return heldText(item);
  const choice = LABELS.triage[item.decision.favorite ? "favorite" : item.decision.verdict === "keep" ? "keep" : "delete"];
  return `${choice}${progress(item)}`;
}

function progress(item) {
  if (item.state === "unsent") return t("triage.sending");
  if (item.state === "pending") return t("triage.waiting");
  if (item.state === "refused") return t("triage.refused", { reason: REASONS[item.reason_code] || t("triage.no_reason") });
  if (item.state === "rejected") return t("triage.not_saved", { reason: NOT_SAVED[item.reason_code] || t("triage.not_accepted") });
  return t("triage.applied");
}

// The status line of the screen. "Not decided" is only read out: no lane pressed and no words is what that looks like,
// and the tray's room is the lanes'.
export function showState(node, item) {
  const more = slots.render("item.status", { item }).join("");
  const said = statusText(item);
  node.textContent = said + more;
  const failed = wasRefused(item);
  node.className = failed ? "refused" : !more && said === t("triage.not_decided") ? "quiet" : "";
}

// LANE-FREE: the lanes of the item on screen. Choosing one stays on the item; its workflow's ▸ (first, so it is in
// sight) opens what that lane can do. A deleted item has no lane to give. ``state`` is the status line, kept after
// AI-LOOK's chip and before the lanes; ``chosen`` redraws after a lane is taken.
export function drawLanes(line, lists, item, state, chosen) {
  const now = standing(lists, item);
  const front = slots.render("lane.front", { item }); // AI-LOOK's chip
  if (now.verdict === "delete") {
    line.replaceChildren(...front, state, el("span", { class: "muted", text: t("triage.deleted_no_lane"), hook: "triage.deleted-note" }));
    return;
  }
  const current = now.lane?.id;
  const scroller = line.parentElement; // the tray
  // A new lane brings the start of the tray back: what it now says, and its workflow's ▸, are there.
  const left = line.dataset.lane === undefined || line.dataset.lane === (current || "") ? scroller?.scrollLeft : 0;
  line.dataset.lane = current || "";
  const tools =
    current && hasTools(item, current)
      ? el("button", { type: "button", class: "chiprow-open", hook: "triage.lane-tools", text: PLACES[current].open, onclick: () => openTools(item, current) })
      : null;
  const pick = (lane) => {
    const triage = currentTriage();
    if (!triage || triage.list[triage.index] !== item || Date.now() < triage.lockedUntil) return;
    if (!triage.ready) return toast(t("triage.still_loading"));
    if (lane.id === current && !lane.album && hasTools(item, current)) return openTools(item, current);
    if (!chooseLane(item, lane)) return;
    chosen();
    openTools(item, lane.id);
  };
  line.replaceChildren(...[...front, state, tools, laneChips(lists, mediaOf(item), current, pick)].filter(Boolean));
  if (scroller) scroller.scrollLeft = left;
}

// DELETE-OWN-LANE: the Delete reasons of a picture that is not decided and in no lane. One tap deletes it with that
// reason and moves on; a plain Delete asks nothing. They have the tray's first part and scroll by themselves, so the
// lanes stay in sight and the picture keeps its height.
export function drawReasons(line, lists, item, chosen) {
  if (!line) return;
  const open = mediaOf(item) === "image" && !standing(lists, item).verdict;
  line.hidden = !open;
  if (!open) return line.replaceChildren();
  if (line.firstChild) return;
  line.append(
    el(
      "div",
      { class: "chips", role: "group", "aria-label": t("triage.delete_because"), hook: "triage.delete-reasons" },
      quickReasons(lists, "image").map(({ id, label }) =>
        el("button", { type: "button", text: label, "data-reason": id, "aria-label": t("triage.delete_for", { label }), hook: "triage.delete-reason", onclick: () => chosen(id) }),
      ),
    ),
  );
}

// Without the PC's lists: the six reason tags, chosen before the decision.
export function tagRow() {
  return el(
    "div",
    { class: "tags", role: "group", "aria-label": t("core.reason_tags"), hook: "triage.tags" },
    TAGS.map(([value, text]) => {
      const button = el("button", {
        type: "button",
        text,
        "data-tag": value,
        hook: `triage.tag-${value}`,
        "aria-pressed": String(currentTriage().tags.has(value)),
      });
      button.addEventListener("click", () => {
        const { tags } = currentTriage();
        if (!tags.delete(value)) tags.add(value);
        button.setAttribute("aria-pressed", String(tags.has(value)));
      });
      return button;
    }),
  );
}
