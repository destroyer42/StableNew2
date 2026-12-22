// A group of clip variants, compared clip by clip (owner Q5: see which is which). Each clip says what differs; Keep
// and Delete are the usual decisions, and review moves on once every clip of the group has one.

import { el, show, toast } from "../../core/dom.js";
import { isHeld } from "../../core/groups.js";
import { buzz } from "../../core/haptic.js";
import { holdLists, keepMembers, laneSheet } from "../../core/lanefree.js";
import { mediaElement, soundButtonFor } from "../../core/media.js";
import { decideUndoably } from "../../core/outbox.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { slots } from "../../core/slots.js";
import { currentTriage, isLast, needsReview } from "../../core/store.js";
import { runName } from "../../core/text.js";

const GROUP = "Clip variants"; // the PC's batch name (src/app/phone_control/clip_assembly.py)
const MODE_KEY = "rg.clipCompare";
const MODES = [["side", "Side by side"], ["flip", "Flip"]];

const isVariant = (item) => item.kind === "video" && Boolean(item.batch?.name?.startsWith(GROUP));

// The clips of this group that the triage holds.
const groupOf = (list, item) => list.filter((other) => isVariant(other) && other.batch.batch_id === item.batch.batch_id);

// What differs: the first of the settings the PC recorded for this clip.
const labelOf = (clip, position) => clip.info?.phone_settings?.split(" · ")[0] || `Clip ${position + 1}`;

// LANE-FREE: a held clip is not decided, so it still takes Keep and Delete.
const decidable = (clip) => needsReview(clip) || isHeld(clip);

const decisionText = (clip) => {
  if (needsReview(clip)) return "";
  if (isHeld(clip)) return "In a lane, not decided";
  if (!clip.decision) return "Reviewed";
  return clip.decision.verdict === "keep" ? "Kept" : "Deleted";
};

const button = (text, label, onclick, className = "") =>
  el("button", { type: "button", class: className, text, "aria-label": label, onclick });

export function claimVariants({ item, step, rerender, advance, showStatus }) {
  if (!isVariant(item)) return false;
  const triage = currentTriage();
  const clips = groupOf(triage.list, item);
  if (clips.length < 2 || !clips.some(needsReview)) return false;
  render({ triage, item, clips, step, rerender, advance, showStatus });
  return true;
}

function render({ triage, item, clips, step, rerender, advance, showStatus }) {
  const { list, index, runId } = triage;
  const loaded = new Set();
  let shown = Math.max(0, clips.indexOf(item));
  let mode = readSetting(MODE_KEY, "side") === "flip" ? "flip" : "side";

  const decide = (chosen, verdict, confirmed = false) => {
    if (currentTriage() !== triage || Date.now() < triage.lockedUntil) return;
    const open = chosen.filter(decidable);
    if (!open.length) return;
    if (open.some((clip) => !loaded.has(clip))) return toast("Still loading");
    const warning = verdict === "delete" && !confirmed && slots.claim("delete.warn", { items: open });
    if (warning) return warning.confirm(() => decide(chosen, verdict, true));
    decideUndoably(
      open.map((clip) => {
        const tags = clip.decision ? clip.decision.tags : [];
        const hold = verdict === "keep" && isHeld(clip) ? holdLists() : null;
        const stays = hold ? keepMembers(hold, clip) : {};
        return [clip, verdict, false, verdict === "keep" ? tags : tags.filter((tag) => tag !== "needs_fix"), stays];
      }),
    );
    buzz();
    toast(verdict === "keep" ? "Kept" : "Deleted");
    if (clips.some(needsReview)) return rerender();
    triage.index = Math.max(...clips.map((clip) => list.indexOf(clip)));
    advance();
  };

  const figures = clips.map((clip, position) => {
    const label = labelOf(clip, position);
    const video = mediaElement(clip);
    const keep = button("Keep", `Keep ${label}`, () => decide([clip], "keep"), "keep");
    const drop = button("Delete", `Delete ${label}`, () => decide([clip], "delete"), "delete");
    const allow = () => {
      loaded.add(clip);
      keep.disabled = drop.disabled = !decidable(clip);
    };
    keep.disabled = drop.disabled = true;
    video.addEventListener("loadedmetadata", allow, { once: true });
    // A clip that cannot be loaded can still be decided.
    video.addEventListener("error", allow, { once: true });
    return el("figure", { class: "variant", "data-label": label }, [
      el("figcaption", { text: label }),
      video,
      soundButtonFor(clip, video),
      el("p", { class: "muted variant-state", text: decisionText(clip) }),
      el("div", { class: "variant-actions" }, [drop, holdLists() ? button("Lane ▾", `Lane for ${label}`, () => laneSheet(clip, `Lane for ${label}`, rerender)) : null, keep].filter(Boolean)),
    ]);
  });
  const stage = el("div", { class: "variants" }, figures);
  const picks = el(
    "div",
    { class: "variant-modes", role: "group", "aria-label": "Clip shown" },
    clips.map((clip, position) => button(`${position + 1}`, `Show ${labelOf(clip, position)}`, () => look(position))),
  );
  const toggles = MODES.map(([value, text]) =>
    button(text, text, () => {
      writeSetting(MODE_KEY, value);
      mode = value;
      draw();
    }),
  );
  function draw() {
    stage.className = `variants ${mode}`;
    toggles.forEach((toggle, i) => toggle.setAttribute("aria-pressed", String(MODES[i][0] === mode)));
    figures.forEach((figure, i) => figure.classList.toggle("shown", i === shown));
    [...picks.children].forEach((pick, i) => pick.setAttribute("aria-pressed", String(i === shown)));
    picks.hidden = mode !== "flip";
  }
  function look(position) {
    shown = position;
    draw();
  }
  draw();

  const previous = button("‹", "Previous item", () => step(-1));
  previous.disabled = index === 0;
  const next = button("›", "Next item", () => step(1));
  next.disabled = isLast(index);
  const rest = clips.filter(needsReview);
  show(
    runName(runId),
    true,
    el("div", { class: "triage" }, [
      el("div", { class: "status" }, [
        el("span", { id: "state", role: "status" }),
        el("span", { class: "muted", text: `${clips.length} variations · ${rest.length} to decide` }),
      ]),
      el("div", { class: "variant-modes", role: "group", "aria-label": "Compare view" }, toggles),
      picks,
      stage,
      ...slots.render("item.result", { item }),
      ...slots.render("item.tools", { item }),
      el("div", { class: "actions variant-all" }, [
        previous,
        button("Keep all", "Keep all", () => decide(rest, "keep"), "keep"),
        next,
      ]),
    ]),
  );
  triage.ready = false; // swipes and the triage's own buttons decide nothing here
  showStatus();
}
