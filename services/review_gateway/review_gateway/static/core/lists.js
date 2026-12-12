// REVIEW-LANES: the PC's reason, lane and album lists (the "review_lists" section) and the chips drawn from them. The
// phone only renders the lists: ids are opaque and the PC checks every one again. Without the section the phone works
// as before, with the six reason tags and no lanes (design 3.8), so a new phone works with an older PC.

import { actionLabel, refreshSection, section } from "./catalog.js";
import { closeSheet, el, sheet, toast } from "./dom.js";
import { canQueue } from "./session.js";
import { readSetting, writeSetting } from "./settings.js";

// Before REVIEW-LANES, and while the PC publishes no lists: every decision's closed tags.
export const TAGS = [
  ["face", "Face"],
  ["hands", "Hands"],
  ["anatomy", "Anatomy"],
  ["artifact", "Artifact"],
  ["prompt_miss", "Prompt miss"],
  ["needs_fix", "Needs fix"],
];
const MAX_REASONS = 8; // the schema's bound on a decision's reasons
const NOTE_MAX = 200;
const OTHER = "other"; // the reason a typed one is kept under; the phone adds it, so it is no chip
const RECENT_KEY = "rg.albums"; // the Gallery albums this phone chose last, newest first
const RECENT = 5;
const TOLD_KEY = "rg.gallery-told"; // the phone said once that Immich keeps what it was given
const ALBUM_NAME = /^[^/\\\u0000-\u001f\u007f-\u009f]{1,80}$/;
const ALBUM_ACTION = "album";

// The lists this phone holds, or null: {body, revision}.
export function reviewLists() {
  const kept = section("review_lists");
  const body = kept?.body;
  if (!body || body.version !== 1 || !Array.isArray(body.reasons) || !Array.isArray(body.lanes)) return null;
  return { body, revision: kept.revision };
}

// Asks the gateway for the lists again (at most once a minute); nothing waits for it. Sections need the queue grant.
export function refreshLists() {
  if (canQueue()) refreshSection("review_lists");
}

export const mediaOf = (item) => (item.kind === "video" ? "clip" : "image");
const byOrder = (a, b) => a.order - b.order;
// What the phone offers: not hidden, retired or the system's own ("done"), for any of these media.
const offered = (entry, media) =>
  !entry.hidden && !entry.retired && !entry.system && [media].flat().some((m) => entry.media.includes(m));
export const reasonsFor = (lists, media, verdict) =>
  lists.body.reasons.filter((r) => r.verdict === verdict && offered(r, media)).sort(byOrder);
const lanesFor = (lists, media) => lists.body.lanes.filter((lane) => offered(lane, media)).sort(byOrder);
const laneOf = (lists, id) => lists.body.lanes.find((lane) => lane.id === id);
// CLIP-REVIEW CR-4: whether the PC offers this lane for this media (a lane an older PC does not know is not).
export const laneOffered = (id, media) => {
  const lists = reviewLists();
  return Boolean(lists) && lanesFor(lists, media).some((lane) => lane.id === id);
};
const defaultLane = (lists, media) => lists.body.default_lane?.[[media].flat()[0]] || "gallery";
const albumLabel = (album) => album.label || album.name;
const albumText = (lists, album) => (album.id ? (lists.body.albums || []).find((a) => a.id === album.id)?.label || "album" : album.name);
const takesAlbum = (lane) => Boolean(lane) && lane.actions.includes(ALBUM_ACTION);

// "Rework · Fix hands", "Gallery · Portraits", "Gallery (default)".
export function laneText(lists, lane, media) {
  const id = lane ? lane.id : defaultLane(lists, media);
  const label = laneOf(lists, id)?.label || id;
  const detail = lane?.action ? actionText(lane.action) : lane?.album ? albumText(lists, lane.album) : "";
  return `${label}${detail ? ` · ${detail}` : ""}${lane ? "" : " (default)"}`;
}

const actionText = (action) => (action === "desk" ? "on the desk" : actionLabel(action) || action);

// The rescue the chosen Delete reasons offer (design 3.4): Face and Hands together give Fix both; a phone action
// before the desk. Null when none, or when its lane is not offered for this media.
export function rescueFor(lists, reasons, media) {
  const found = reasons.map((id) => lists.body.reasons.find((r) => r.id === id)?.rescue).filter(Boolean);
  const lane = (wanted) => laneOf(lists, wanted.lane);
  const usable = found.filter((wanted) => lane(wanted) && offered(lane(wanted), media));
  if (!usable.length) return null;
  const actions = new Set(usable.map((wanted) => wanted.action));
  const both = actions.has("fix_face") && actions.has("fix_hands") && lane(usable[0]).actions.includes("fix_both");
  if (both) return { lane: usable[0].lane, action: "fix_both" };
  const chosen = usable.find((wanted) => wanted.action && wanted.action !== "desk") || usable[0];
  return lane(chosen).actions.includes(chosen.action) ? chosen : { lane: chosen.lane };
}

// A lane named for what the owner is doing, not for where the item sits ("✚ Make again instead?").
const RESCUE_WORDS = { again: "Make again" };
export const rescueText = (lists, rescue) =>
  rescue.action === "desk"
    ? "Rework (on the desk)"
    : rescue.action
      ? actionText(rescue.action)
      : RESCUE_WORDS[rescue.lane] || laneOf(lists, rescue.lane)?.label || rescue.lane;

// A decision's members for these choices: only what was chosen, with the revision of the lists it was chosen from. A
// member that is undefined is not sent (and is taken off a held record). Typed text is a reason by itself.
export function membersFor(lists, { verdict, reasons = [], note = "", lane = null }) {
  const members = { reasons: undefined, note: undefined, lane: undefined, lists_revision: undefined };
  const typed = note.trim().slice(0, NOTE_MAX);
  const other = typed && !reasons.includes(OTHER) && lists.body.reasons.some((reason) => reason.id === OTHER && !reason.retired);
  const given = other ? [...reasons, OTHER] : reasons;
  if (given.length) members.reasons = given.slice(0, MAX_REASONS);
  if (typed) members.note = typed;
  if (lane && verdict === "keep") members.lane = lane;
  if (members.reasons || members.note || members.lane) members.lists_revision = lists.revision;
  return members;
}

function chipGroup(label, entries, pressed, onTap) {
  return el(
    "div",
    { class: "chips", role: "group", "aria-label": label },
    entries.map((entry) =>
      el("button", {
        type: "button",
        text: entry.label,
        "data-chip": entry.id,
        "aria-pressed": String(pressed(entry.id)),
        onclick: () => onTap(entry.id),
      }),
    ),
  );
}

function toggled(state, id) {
  const on = state.reasons.includes(id);
  if (!on && state.reasons.length >= MAX_REASONS) {
    toast(`At most ${MAX_REASONS} reasons`);
    return state.reasons;
  }
  return on ? state.reasons.filter((other) => other !== id) : [...state.reasons, id];
}

// LANE-FREE: the lanes as chips for one item, ``current`` pressed. ``pick`` gets the lane member ({id, album?}); a lane
// with albums asks which one first.
export function laneChips(lists, media, current, pick, cancel = closeSheet) {
  const lanes = lanesFor(lists, media).map((lane) => (takesAlbum(lane) ? { ...lane, label: `${lane.label} ▾` } : lane));
  return chipGroup("Lane for this item", lanes, (id) => id === current, (id) => {
    if (!takesAlbum(laneOf(lists, id))) return pick({ id });
    pickAlbum(lists, (album) => pick(album ? { id, album: albumMember(album) } : { id }), cancel);
  });
}

// The chips for one decision's ``state`` ({verdict, reasons, note, lane, why}): one group at a time, so the chip row
// stays one line. Why? + swaps the lanes for the Keep reasons. Each tap changes the state and calls ``change(state)``;
// a Delete's reasons have a line of text before them, and each letter typed there calls ``noted()`` instead: drawing
// the chips again would close the keyboard. ``rescue(found)`` is offered only where the caller passes it, and
// ``cancel`` is what backing out of the album picker does.
// ``withLanes: false`` leaves a Keep only its Why? (LANE-FREE: the lanes are the item's).
// CLIP-REVIEW CR-4: ``offer`` ({lane}) is the rescue a Delete always has when its reasons give none (a clip's "Make
// again"), and ``askWhy: false`` leaves a Delete only that, for a clip a rating has already explained.
export function choiceNodes(lists, media, state, options) {
  const { change, noted = () => {}, rescue = null, cancel = closeSheet, withLanes = true, offer = null, askWhy = true } = options;
  const set = (values) => change(Object.assign(state, values));
  if (state.verdict === "delete") {
    const extra = offer && laneOf(lists, offer.lane) && offered(laneOf(lists, offer.lane), media) ? offer : null;
    const found = rescue && (rescueFor(lists, state.reasons, media) || extra);
    const rescueButton = found
      ? el("button", { type: "button", class: "rescue", text: `✚ ${rescueText(lists, found)} instead?`, onclick: () => rescue(found) })
      : null;
    if (!askWhy) return rescueButton ? [rescueButton] : [];
    const reasons = reasonsFor(lists, media, "delete").filter((reason) => reason.id !== OTHER);
    const chips = chipGroup("Why it was deleted", reasons, (id) => state.reasons.includes(id), (id) => set({ reasons: toggled(state, id) }));
    return [rescueButton, noteLine(state, noted), chips].filter(Boolean);
  }
  const fallback = defaultLane(lists, media);
  const lanes = lanesFor(lists, media).map((lane) => (takesAlbum(lane) ? { ...lane, label: `${lane.label} ▾` } : lane));
  const pick = (id) => {
    const lane = laneOf(lists, id);
    const chosen = (album) => set({ lane: album ? { id, album: albumMember(album) } : id === fallback ? null : { id } });
    if (takesAlbum(lane)) return pickAlbum(lists, chosen, cancel);
    set({ lane: state.lane?.id === id ? null : { id } });
  };
  const back = withLanes ? "‹ Lanes" : "‹ Back";
  const why = el("button", { type: "button", "aria-pressed": String(state.why), text: state.why ? back : "Why? +", onclick: () => set({ why: !state.why }) });
  if (state.why) {
    const kept = reasonsFor(lists, media, "keep");
    return [el("div", { class: "chips" }, [why]), chipGroup("Why it was kept", kept, (id) => state.reasons.includes(id), (id) => set({ reasons: toggled(state, id) }))];
  }
  if (!withLanes) return [el("div", { class: "chips" }, [why])];
  const pressed = (id) => (state.lane ? state.lane.id === id : id === fallback);
  return [chipGroup("Where it goes", lanes, pressed, pick), el("div", { class: "chips" }, [why])];
}

function noteLine(state, noted) {
  const input = el("input", {
    type: "text",
    maxlength: String(NOTE_MAX),
    enterkeyhint: "done",
    "aria-label": "Why it was deleted, in your words",
    placeholder: "Type a reason…",
    oninput: () => {
      state.note = input.value;
      noted();
    },
    onkeydown: (event) => event.key === "Enter" && input.blur(), // closes the keyboard; the text is kept already
  });
  input.value = state.note;
  return el("div", { class: "note-line" }, [input]);
}

// --- albums (design 3.6) ------------------------------------------------------------------------------------------

const albumMember = (album) => (album.id ? { id: album.id } : { name: album.name });

function recentAlbums(listed) {
  const known = (album) => (album.id ? listed.some((l) => l.id === album.id) : ALBUM_NAME.test(album.name || ""));
  return readSetting(RECENT_KEY, []).filter(known).slice(0, RECENT);
}

// The Gallery album picker: this phone's recent albums, the PC's list, then a new name. ``onPick(null)`` is the run
// album only; ``onCancel`` is called when the owner backs out.
export function pickAlbum(lists, onPick, onCancel = closeSheet) {
  const listed = lists.body.albums || [];
  const recent = recentAlbums(listed);
  const same = (one, other) => (one.id ? one.id === other.id : one.name === other.name);
  const choose = (album) => {
    if (album) writeSetting(RECENT_KEY, [album, ...readSetting(RECENT_KEY, []).filter((a) => !same(a, album))].slice(0, RECENT));
    closeSheet();
    onPick(album);
  };
  const row = (album) => el("button", { type: "button", text: albumLabel(album), onclick: () => choose(album) });
  const input = el("input", { type: "text", maxlength: "80", "aria-label": "New album name", placeholder: "New album…" });
  const error = el("p", { class: "error" });
  const add = () => {
    const name = input.value.trim();
    if (!ALBUM_NAME.test(name)) return (error.textContent = "A name of 1 to 80 characters, without / or \\.");
    const listedAlready = listed.find((album) => album.label === name);
    choose(listedAlready ? { id: listedAlready.id, label: listedAlready.label } : { name });
  };
  sheet(
    el("h2", { text: "Gallery album" }),
    el("p", { class: "muted", text: "It goes into its run's album as well, as always." }),
    el("div", { class: "choices" }, [
      el("button", { type: "button", text: "Run album only", onclick: () => choose(null) }),
      ...recent.map(row),
      ...listed.filter((album) => !recent.some((r) => same(r, album))).map((album) => row({ id: album.id, label: album.label })),
    ]),
    input,
    error,
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", text: "Cancel", onclick: onCancel }),
      el("button", { type: "button", class: "primary", text: "Add album", onclick: add }),
    ]),
  );
}

// Moving an item out of a Gallery album removes nothing from Immich (its key cannot): said once on this phone.
export function noteLeavingAlbum(before, after) {
  if (!before?.album || after?.album || readSetting(TOLD_KEY, false)) return;
  writeSetting(TOLD_KEY, true);
  toast("Immich keeps it in the album it was added to");
}

// --- a selection's decision (design 3.3) ----------------------------------------------------------------------------

// The chips for many items at once, then "Apply to N". ``apply({tags, members})`` gets the old tags for a PC without
// lists, else the REVIEW-LANES members. ``warnings`` are texts shown before a Delete.
export function decisionSheet({ verdict, media, count, max, warnings = [], apply }) {
  const lists = reviewLists();
  const state = { verdict, reasons: [], note: "", lane: null, why: false, tags: [] };
  const draw = () => {
    const tags = TAGS.filter(([id]) => (verdict === "keep") === (id === "needs_fix")).map(([id, label]) => ({ id, label }));
    const chips = lists
      ? choiceNodes(lists, media, state, { change: draw, cancel: draw })
      : [chipGroup("Reason tags", tags, (id) => state.tags.includes(id), (id) => {
          state.tags = state.tags.includes(id) ? state.tags.filter((t) => t !== id) : [...state.tags, id];
          draw();
        })];
    const tooMany = count > max;
    const go = el("button", {
      type: "button",
      class: "primary",
      text: tooMany ? `At most ${max} at once` : `Apply to ${count}`,
      onclick: () => {
        closeSheet();
        apply({ tags: state.tags, members: lists ? membersFor(lists, state) : {} });
      },
    });
    go.disabled = tooMany || count === 0;
    sheet(
      el("h2", { text: verdict === "keep" ? `Keep ${count}` : `Delete ${count}` }),
      lists && verdict === "keep" ? el("p", { class: "muted", text: `→ ${laneText(lists, state.lane, media)}` }) : null,
      ...chips,
      ...warnings.map((text) => el("p", { text })),
      el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: "Cancel", onclick: closeSheet }), go]),
    );
  };
  draw();
}
