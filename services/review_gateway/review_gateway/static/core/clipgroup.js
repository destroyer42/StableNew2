// CLIP-REVIEW CR-3 (REVIEW_GATEWAY section 48): what the phone knows about a group of clip variants. Pure: no page, no
// storage, so the same code runs under Node. The PC forms the groups (a clip's ``clip_group``: group, order, of,
// varies); the phone only lists the members the gateway holds by the group's id, decided or not, and never guesses a
// group from names or times.

import { memberHeld, memberNeedsReview } from "./groups.js";

export const GROUP_MAX = 6;
const ID = /^[0-9a-f]{16}$/;
// What a "Best, delete rest" gives the clips it deletes, unless a bad rating already says why (design 3.3).
export const REST_REASON = "duplicate";

// The group a clip is in, or "" for a clip published without one.
export const groupId = (item) => (item?.kind === "video" && ID.test(item.clip_group?.group ?? "") ? item.clip_group.group : "");
// The run id the gateway lists one group's members by (every member, whatever its state).
export const groupRun = (id) => `clipgroup:${id}`;
export const keyOf = (item) => `${item.library_id}/${item.sha256}`;

// Still to decide: not decided (or refused, or not saved), or held in a lane without a decision (LANE-FREE).
export const isOpen = (member) => memberNeedsReview(member) || memberHeld(member);

// The group's clips among ``items``, in the order the PC gave them (oldest first).
export function membersIn(items, id) {
  return items
    .filter((item) => groupId(item) === id)
    .sort((a, b) => a.clip_group.order - b.clip_group.order || String(a.created_at).localeCompare(String(b.created_at)));
}

// How many clips the group has: what the PC says it has, never more than six, and at least the clips here.
export const sizeOf = (members) => Math.min(GROUP_MAX, Math.max(2, members.length, ...members.map((member) => Number(member.clip_group?.of) || 0)));

// "Seed 41" for a clip, or "Clip 2" when the PC said nothing differs.
export const labelOf = (member, position) => member.clip_group?.varies || `Clip ${position + 1}`;

// A clip's state for the member list and the status line. ``kind``: open, held, kept, favorite, deleted or reviewed;
// ``progress``: how far its decision has got (sending, waiting for the PC, refused, not saved, applied).
export function stateOf(member) {
  const progress = member.state === "unsent" ? "sending" : member.state === "pending" ? "waiting" : ["refused", "rejected"].includes(member.state) ? member.state : "applied";
  if (memberNeedsReview(member)) return { kind: "open", progress: member.state === "undecided" ? "" : progress };
  if (memberHeld(member)) return { kind: "held", progress };
  const decision = member.decision;
  if (!decision) return { kind: "reviewed", progress };
  if (decision.verdict === "delete") return { kind: "deleted", progress };
  return { kind: decision.favorite ? "favorite" : "kept", progress };
}

// The clip a decided Best names (its decision said ``best``), else the one marked and not decided yet. ``marked`` is
// the key of the clip marked on this phone, or "". ``{key, decided}``, or null when the group has no Best.
export function bestOf(members, marked) {
  const decided = members.find((member) => !isOpen(member) && member.decision?.clip_review?.best === true);
  if (decided) return { key: keyOf(decided), decided: true };
  const open = members.find((member) => isOpen(member) && keyOf(member) === marked);
  return open ? { key: marked, decided: false } : null;
}

// Marking: a Best may be put on a clip still to decide, while no decided clip is the Best; marking the one that is
// marked takes the mark off. Returns the new mark ("" for none).
export function toggled(members, marked, member) {
  if (!isOpen(member) || bestOf(members, "")?.decided) return marked;
  return keyOf(member) === marked ? "" : keyOf(member);
}

// What "Best, delete rest" does: keep the Best, delete every other clip still to decide. A decided clip is left as it
// is. ``null`` until a Best is marked on a clip that is still to decide.
export function restPlan(members, marked) {
  const best = members.find((member) => isOpen(member) && keyOf(member) === marked);
  if (!best) return null;
  return { keep: best, drop: members.filter((member) => member !== best && isOpen(member)) };
}

// The ``group`` a decision's ``clip_review`` carries (see ``wireOf`` in clipratings.js): the group, its size, and
// whether this clip is the Best (``false`` for another clip once the group has one; absent while it has none).
export function wireGroup(members, member, marked) {
  const best = bestOf(members, marked);
  const own = keyOf(member);
  return { id: member.clip_group.group, size: sizeOf(members), ...(best ? { best: best.key === own } : {}) };
}
