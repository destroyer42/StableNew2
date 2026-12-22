// PHONE-UX-31: the variations of one prompt, four to a screen (core/itemscreen.js, through the decide screen's zones).
// A tap marks a keeper. "Delete all" and "Keep N, delete the rest" are one decision under one Undo; "One by one" opens
// the usual screen for this set. More than one item is on screen, so no swipe decides: a sideways swipe only pages.

import { el, show, toast } from "../../core/dom.js";
import { buzz } from "../../core/haptic.js";
import { t } from "../../core/labels.js";
import { mediaElement } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { picksKeepers } from "../../core/prefs.js";
import { slots } from "../../core/slots.js";
import { currentTriage, needsReview, reviewTotal } from "../../core/store.js";
import { runName } from "../../core/text.js";
import { PAGE, choicesFor, pagesOf, setKey, setOf } from "./sets.js";

const BY = "keepers";
// The keepers marked on this phone, by set (they come back with an Undo), and the sets opened one by one. Both last
// until the page is loaded again.
const marks = new Map();
const single = new Set();

const idOf = (item) => `${item.library_id}/${item.sha256}`;

export function claimKeepers(context) {
  if (!picksKeepers()) return false;
  const triage = currentTriage();
  const { item } = context;
  const key = `${triage.runId} ${setKey(item)}`;
  if (single.has(key)) return false;
  const members = setOf(triage.list, item, needsReview);
  if (!members.length) return false;
  render(context, triage, members, key);
  return true;
}

function render({ item, screen, step, advance, rerender, showStatus, chips }, triage, members, key) {
  const { list } = triage;
  if (!marks.has(key)) marks.set(key, new Set());
  const marked = marks.get(key);
  const kept = () => members.filter((member) => marked.has(idOf(member)));
  const loaded = new Set();

  const cell = (member, at) => {
    const media = mediaElement(member);
    const node = el("button", { type: "button", class: "keepers-cell", "aria-label": t("keepers.pick", { n: at + 1 }), hook: "keepers.cell" }, [
      media,
      el("span", { class: "keepers-tick", text: `✓ ${t("keepers.word")}`, hook: "keepers.tick" }),
    ]);
    const allow = () => {
      loaded.add(member);
      draw();
    };
    media.addEventListener("load", allow, { once: true });
    media.addEventListener("error", allow, { once: true }); // a picture that cannot be loaded can still be decided
    node.addEventListener("click", () => {
      if (!marked.delete(idOf(member))) marked.add(idOf(member));
      buzz();
      draw();
    });
    return node;
  };
  const cells = members.map(cell);
  const pages = pagesOf(cells).map((page) => el("div", { class: "keepers-page", hook: "keepers.page" }, page));
  const strip = el("div", { class: "keepers-pages", hook: "keepers.pages" }, pages);
  const [info] = slots.render("item.info", { item });
  const stage = el("div", { class: "stage keepers-stage" }, [strip, info]);

  const count = el("span", { role: "status", hook: "keepers.count" });
  const action = (className, text, hook, onclick) => el("button", { type: "button", class: className, text, hook, onclick });
  const drop = action("delete", t("keepers.delete_all"), "keepers.delete-all", () => decide(new Set()));
  const one = action("", t("keepers.one_by_one"), "keepers.one-by-one", () => {
    single.add(key);
    rerender();
  });
  const rest = action("keep", "", "keepers.keep-rest", () => decide(new Set(kept())));

  function draw() {
    cells.forEach((node, at) => node.setAttribute("aria-pressed", String(marked.has(idOf(members[at])))));
    const n = kept().length;
    const more = members.length > PAGE ? ` · ${t("keepers.swipe_page")}` : "";
    count.textContent = `${t("keepers.marked", { kept: n, total: members.length })}${more}`;
    rest.textContent = t("keepers.keep_rest", { kept: n });
    const ready = loaded.size === members.length;
    drop.disabled = !ready;
    rest.disabled = !ready || !n;
  }

  function decide(keep, confirmed = false) {
    if (currentTriage() !== triage || Date.now() < triage.lockedUntil) return;
    if (loaded.size < members.length) return toast(t("triage.still_loading"));
    const dropped = members.filter((member) => !keep.has(member));
    const warning = !confirmed && dropped.length && slots.claim("delete.warn", { items: dropped });
    if (warning) return warning.confirm(() => decide(keep, true));
    decideUndoably(choicesFor(members, keep), BY);
    marks.set(key, new Set([...keep].map(idOf)));
    buzz();
    toast(keep.size ? t("keepers.done", { kept: keep.size, dropped: dropped.length }) : t("keepers.deleted_all", { n: dropped.length }));
    // On to the first item after this one that is not of the set; past the end, the summary (or the next page).
    const after = list.findIndex((other, at) => at > triage.index && !members.includes(other));
    triage.index = after < 0 ? list.length - 1 : after - 1;
    advance();
  }

  const choices = [drop, el("div", { class: "middle" }, [one]), rest];
  const node = screen({ kind: "multi keepers", info, stage, tray: [count], choices, last: [chips()] });
  // The strip says where the set is in the list; its arrows go to the nearest item that is not of the set.
  const positions = members.map((member) => list.indexOf(member));
  const places = { first: Math.min(...positions) + 1, last: Math.max(...positions) + 1, total: reviewTotal() };
  node.querySelector('[data-hook="triage.position"]').textContent = t("keepers.place", places);
  const outside = (at) => !members.includes(list[at]);
  const before = list.findLastIndex((_, at) => at < triage.index && outside(at));
  const after = list.findIndex((_, at) => at > triage.index && outside(at));
  for (const [hook, direction, to] of [["triage.previous", -1, before], ["triage.next", 1, after < 0 ? list.length : after]]) {
    const old = node.querySelector(`[data-hook="${hook}"]`);
    const arrow = old.cloneNode(true);
    arrow.disabled = to < 0 || (to >= list.length && !triage.next);
    arrow.addEventListener("click", () => {
      triage.index = to - direction;
      step(direction);
    });
    old.replaceWith(arrow);
  }
  show(runName(triage.runId), true, node);
  triage.ready = false; // swipes, keys and the decide screen's own buttons decide nothing here
  draw();
  showStatus();
}
