// CLIP-REVIEW CR-3 (REVIEW_GATEWAY section 48): a group of clip variants on the clip-review screen. The PC says which
// clips are one group (a clip's ``clip_group``); the gateway lists every member by the group's id, so the group is whole
// however many other clips there are, a member decided on another phone is shown greyed, and a member published late is
// there when the group is opened.
//
// One clip is shown (full size) or all of them (side by side); the ratings, Delete and Keep act on the clip shown.
// PHONE-UX-09B: the shared item screen (core/itemscreen.js): Delete on the left, ★ Best and "Best, delete rest" in the
// middle, Keep on the right; the arrows are the strip's. ★ Best marks one clip, and "Best, delete rest" keeps it and deletes the others still to decide, in one decision held
// for one Undo (the same hold every decision has, so one Undo takes the whole group back). The mark is not sent by
// itself: it goes with the decision of the clip it is on (``clip_review.best``) and of every other clip decided after.

import { forgetRatings, ratingChip, ratingsClaimed, ratingsOf } from "../../core/clipchips.js";
import {
  REST_REASON,
  bestOf,
  groupId,
  groupRun,
  isOpen,
  keyOf,
  labelOf,
  membersIn,
  restPlan,
  sizeOf,
  stateOf,
  toggled,
  wireGroup,
} from "../../core/clipgroup.js";
import { categoriesFor, derivesReason, wireOf } from "../../core/clipratings.js";
import { el, show, toast } from "../../core/dom.js";
import { buzz } from "../../core/haptic.js";
import { t } from "../../core/labels.js";
import { layoutChoices } from "../../core/itemscreen.js";
import { itemLinks } from "../../core/itemsettings.js";
import { holdLists, keepMembers } from "../../core/lanefree.js";
import { membersFor, reviewLists } from "../../core/lists.js";
import { mediaElement, soundButtonFor, startsItself } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { currentTriage, loadRun } from "../../core/store.js";
import { runName } from "../../core/text.js";

const BY = "clipgroup"; // a decision made here puts away the chip row of an earlier one
const VIEW_KEY = "rg.clipGroupView";
const WORDS = { open: "to decide", held: "in a lane", kept: "kept", favorite: "favorite", deleted: "deleted", reviewed: "reviewed" };
const PROGRESS = { sending: " · saved on this phone", waiting: " · sent", refused: " · needs you", rejected: " · needs you", applied: "" };

// The clip marked Best on this phone, by group (the key of the clip). Lost when the page is loaded again.
const marks = new Map();
// The clips the owner chose to open alone (a clip's own screen), until the page is loaded again.
const alone = new Set();

const keepHook = (node) => ((node.dataset.hook = "clipgroup.keep"), node); // the tests wait on it
const button = (text, label, onclick, className = "") =>
  el("button", { type: "button", class: className, text, ...(label ? { "aria-label": label } : {}), onclick });

// A clip of a group is shown as one only when the PC says the group has more than one clip and takes ratings.
export function claimGroup(context) {
  const { item } = context;
  const id = groupId(item);
  if (!id || !(item.clip_group.of >= 2) || !ratingsClaimed() || alone.has(keyOf(item))) return false;
  open(context, id);
  return true;
}

async function open(context, id) {
  const triage = currentTriage();
  const { item, rerender } = context;
  const here = () => currentTriage() === triage && triage.list[triage.index] === item;
  show(
    runName(triage.runId),
    true,
    el("div", { class: "triage cr crg" }, [
      el("div", { class: "status" }, [el("span", { role: "status", text: t("triage.group.loading") })]),
      el("div", { class: "stage" }),
    ]),
  );
  let members = [];
  try {
    members = membersIn(await loadRun(groupRun(id)), id);
  } catch {
    /* the gateway cannot be asked: the clip is shown on its own */
  }
  if (!here()) return;
  if (members.length < 2 || !members.some((member) => keyOf(member) === keyOf(item))) {
    alone.add(keyOf(item));
    return rerender();
  }
  render(context, id, members);
}

function render({ item, screen, advance, rerender }, id, members) {
  const triage = currentTriage();
  const { list, runId } = triage;
  const hold = holdLists();
  const loaded = new Set();
  let linked = null; // the clip the info panel's open buttons are about
  const marked = () => marks.get(id) || "";
  let shown = Math.max(0, members.findIndex((member) => keyOf(member) === keyOf(item)));
  let mode = readSetting(VIEW_KEY, "flip") === "side" ? "side" : "flip";

  // --- the clips ---------------------------------------------------------------------------------------------------
  const figures = members.map((member, at) => {
    const video = mediaElement(member);
    // A clip that cannot be loaded (a browser without its codec) can still be decided.
    const allow = () => {
      loaded.add(member);
      draw();
    };
    video.addEventListener("loadedmetadata", allow, { once: true });
    video.addEventListener("error", allow, { once: true });
    const caption = el("figcaption");
    const figure = el("figure", { class: "cg-clip", "data-member": String(at) }, [video, caption, soundButtonFor(member, video)]);
    figure.addEventListener("click", () => mode === "side" && look(at));
    return { member, video, caption, figure };
  });
  const stage = el("div", { class: "stage cg" }, figures.map((entry) => entry.figure));

  // --- the two chip rows --------------------------------------------------------------------------------------------
  const ratingsRow = el("div", { class: "cr-row cr-ratings", role: "group", "aria-label": t("triage.group.rate") });
  const picks = members.map((member, at) => button("", `Show ${labelOf(member, at)}`, () => look(at), "cg-pick"));
  const flip = button("⇆", t("triage.group.flip"), () => {
    mode = mode === "flip" ? "side" : "flip";
    writeSetting(VIEW_KEY, mode);
    const at = figures[shown].video.currentTime;
    if (Number.isFinite(at)) for (const entry of figures) entry.video.currentTime = at; // the same moment in each
    draw();
  });
  const best = button(t("triage.group.best"), t("triage.group.mark_best"), () => {
    const next = toggled(members, marked(), members[shown]);
    if (next === marked()) return toast(bestOf(members, "")?.decided ? "This group already has its Best" : "Only a clip still to decide can be the Best");
    if (next) marks.set(id, next);
    else marks.delete(id);
    draw();
  }, "cg-best");
  best.dataset.hook = "clipgroup.best";
  const membersRow = el("div", { class: "cr-row cr-members", role: "group", "aria-label": t("triage.group.variations") }, [...picks, flip]);

  // --- the choices --------------------------------------------------------------------------------------------------
  const hooked = (hook, node) => ((node.dataset.hook = hook), node);
  const drop = hooked("clipgroup.delete", button(t("triage.group.delete"), t("triage.group.delete"), () => decide("delete"), "delete")); // on the clip shown
  const keep = keepHook(button(t("triage.group.keep"), t("triage.group.keep"), () => decide("keep"), "keep"));
  const rest = hooked("clipgroup.rest", button(t("triage.group.best_rest"), "", bestDeleteRest, "rest"));
  const state = el("span", { id: "group-state", role: "status", hook: "clipgroup.state" });
  const alonely = hooked("clipgroup.alone", button(t("triage.group.open_alone"), "", openAlone));

  function draw() {
    const member = members[shown];
    const openNow = isOpen(member);
    const ready = loaded.has(member);
    const plan = restPlan(members, marked());
    const mark = bestOf(members, marked());
    stage.className = `stage cg ${mode === "side" ? "side" : ""}`;
    figures.forEach((entry, at) => {
      const kind = stateOf(entry.member).kind;
      entry.figure.classList.toggle("shown", at === shown);
      entry.figure.classList.toggle("decided", !isOpen(entry.member));
      entry.caption.textContent = `${at + 1} · ${labelOf(entry.member, at)}${isOpen(entry.member) ? "" : ` · ${WORDS[kind]}`}`;
      entry.video.controls = mode === "flip";
      if (mode === "flip" && at !== shown) entry.video.pause();
      else if (startsItself()) entry.video.play?.().catch(() => {}); // a clip the browser cannot play stays as it is
    });
    if (linked !== member) links.replaceChildren(...itemLinks((linked = member))); // of the clip shown
    picks.forEach((pick, at) => {
      const entry = members[at];
      const done = stateOf(entry);
      const star = mark?.key === keyOf(entry) ? "★" : "";
      const sign = !isOpen(entry) ? (done.kind === "deleted" ? "✗" : "✓") : "";
      pick.textContent = `${at + 1}${star || sign}`;
      pick.setAttribute("aria-pressed", String(at === shown));
      pick.classList.toggle("decided", !isOpen(entry));
    });
    ratingsRow.replaceChildren(
      ...categoriesFor(member).map((category) => {
        const chip = ratingChip(category, ratingsOf(member));
        chip.disabled = !openNow;
        return chip;
      }),
    );
    flip.setAttribute("aria-pressed", String(mode === "side"));
    best.setAttribute("aria-pressed", String(mark?.key === keyOf(member)));
    best.disabled = toggled(members, marked(), member) === marked(); // nothing a tap could change
    drop.disabled = keep.disabled = !openNow || !ready;
    rest.disabled = !plan || !members.filter(isOpen).every((entry) => loaded.has(entry));
    rest.setAttribute(
      "aria-label",
      plan
        ? `${t("triage.group.best_rest")}: keeps ${labelOf(plan.keep, members.indexOf(plan.keep))}, deletes ${plan.drop.length}`
        : t("triage.group.best_first"),
    );
    const now = stateOf(member);
    const waiting = members.filter(isOpen).length;
    state.textContent = `${labelOf(member, shown)} · ${WORDS[now.kind]}${PROGRESS[now.progress] || ""} · ${waiting} of ${sizeOf(members)} to decide`;
    state.className = now.progress === "refused" || now.progress === "rejected" ? "refused" : "";
  }

  function look(position) {
    if (position === shown) return;
    const from = figures[shown].video.currentTime;
    if (mode === "flip" && Number.isFinite(from)) figures[position].video.currentTime = from; // the same moment
    shown = position;
    draw();
  }

  // --- deciding -----------------------------------------------------------------------------------------------------
  const guarded = () => currentTriage() === triage && Date.now() >= triage.lockedUntil;

  // After a decision: the next clip still to decide, or the next item once the group has none left.
  function proceed() {
    const open = members.map((member, at) => [member, at]).filter(([member]) => isOpen(member));
    if (open.length) {
      shown = (open.find(([, at]) => at > shown) || open[0])[1];
      return draw();
    }
    const inGroup = new Set(members.map(keyOf));
    const after = list.findIndex((other, at) => at > triage.index && !inGroup.has(keyOf(other)));
    triage.index = after < 0 ? list.length - 1 : after - 1;
    advance();
  }

  // The decision of one clip: its ratings, and the group it is in (and whether it is the Best), ride with it.
  const choiceFor = (member, verdict, reasons) => {
    const ratings = ratingsOf(member);
    const group = wireGroup(members, member, marked());
    const lane = verdict === "keep" && hold ? keepMembers(hold, member) : {};
    const lists = reviewLists();
    const why = verdict === "delete" && reasons.length && lists ? membersFor(lists, { verdict, reasons }) : {};
    return [member, verdict, false, [], { ...lane, ...why, clip_review: wireOf(ratings, member, group) }];
  };

  function decide(verdict) {
    if (!guarded()) return;
    const member = members[shown];
    if (!isOpen(member)) return;
    if (!loaded.has(member)) return toast("Still loading");
    if (verdict === "delete" && marked() === keyOf(member)) marks.delete(id); // a deleted clip is not the Best
    const choice = choiceFor(member, verdict, []);
    forgetRatings(member);
    decideUndoably([choice], BY);
    buzz();
    toast(verdict === "keep" ? "Kept" : "Deleted");
    proceed();
  }

  // OD-C7: no confirm for each clip. The button says what it does and one Undo takes the whole group back.
  function bestDeleteRest() {
    if (!guarded()) return;
    const plan = restPlan(members, marked());
    if (!plan) return toast("Mark the Best first");
    if (!members.filter(isOpen).every((member) => loaded.has(member))) return toast("Still loading");
    const lists = reviewLists();
    const reasoned = lists?.body.reasons.some((reason) => reason.id === REST_REASON && reason.media?.includes("clip"));
    const choices = [
      choiceFor(plan.keep, "keep", []),
      ...plan.drop.map((member) => choiceFor(member, "delete", reasoned && !derivesReason(ratingsOf(member), member) ? [REST_REASON] : [])),
    ];
    for (const [member] of choices) forgetRatings(member);
    decideUndoably(choices, BY);
    buzz();
    toast(`Kept ${labelOf(plan.keep, members.indexOf(plan.keep))} · deleted ${plan.drop.length}`);
    proceed();
  }

  function openAlone() {
    const member = members[shown];
    const at = list.findIndex((other) => keyOf(other) === keyOf(member));
    if (at < 0) return toast("This clip is not in the list being reviewed");
    alone.add(keyOf(member));
    triage.index = at;
    rerender();
  }

  const links = el("div", { class: "cg-original" });
  const info = el("div", { class: "info", hidden: "" }, [el("p", { class: "muted", text: t("triage.group.about") }), links]);
  stage.append(info);
  const tray = [state, ratingsRow, membersRow, alonely];
  const choices = layoutChoices(drop, [best, rest], keep);
  show(runName(runId), true, screen({ kind: "multi cr crg", info, stage, tray, trayKind: "cr-tray", choices, last: [] }));
  draw();
}
