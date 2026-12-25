// REVIEW-LANES 3.9 (LANES-I): a job's stage versions of one picture (txt2img, then ADetailer, then an upscale) come
// from a gateway asked with ?groups=1 as ONE entry: the final's item with `group.members` in stage order, each with its
// own state and decision. A group decision is one ordinary decision per member, Keeps first, so the PC can name the kept
// member on each set-aside Delete (LANES-H), and one Undo takes them all back. The compare view, the chip row, the run
// grid and batch select all decide through `groupChoices`, so they agree.

import { LABELS, t } from "./labels.js";

const TODO = ["undecided", "refused", "rejected"];
const NAMES = LABELS.core.stage;

export const isStageGroup = (item) =>
  item?.group?.kind === "stage" && Array.isArray(item.group.members) && item.group.members.length > 1;

// The items a decision on this entry decides: every member of a stage group, else the item itself.
export const membersOf = (item) => (isStageGroup(item) ? item.group.members : [item]);
export const finalOf = (item) => membersOf(item).at(-1);
export const memberNeedsReview = (item) => TODO.includes(item.state);
// A decision the PC did not take says nothing, also once the item has been sent for rework since (store markRework).
export const wasRefused = (item) => ["refused", "rejected"].includes(item.state === "rework" ? item.before : item.state);

// LANE-FREE: waiting in a lane, not decided (a refused or unsaved hold is to review again). A group with a held member
// waits with it.
export const memberHeld = (item) => item.decision?.verdict === "hold" && !["refused", "rejected"].includes(item.state);
export const isHeld = (item) => membersOf(item).some(memberHeld);

// "txt2img", "+ADetailer", "+Upscale": each member's stage, from its place in the job's stage path.
export function stageLabels(item) {
  const path = String(item.group?.stage_path || "").split("+");
  return membersOf(item).map((member, index) => {
    const order = Number(member.stage_group?.order) || index + 1;
    const stage = path[order - 1] || t("core.stage_n", { n: order });
    const name = NAMES[stage] || stage.replace(/_/g, " ");
    return order > 1 ? `+${name}` : name;
  });
}

// How a group is decided (design 3.9): "final" keeps the final and sets the others aside, "this" keeps the member at
// `left` and sets the others aside, "both" keeps every member, "neither" deletes every member.
const ROLES = { final: ["chosen", "superseded"], this: ["chosen", "superseded"], both: ["both", "both"], neither: ["neither", "neither"] };

// The decideUndoably choices ([item, verdict, favorite, tags, extra]) for a group decision, Keeps first. `keep` (or
// `keep(member)`, for what each kept member carries by itself) and `drop` are the REVIEW-LANES members for the kept and the deleted members; the favourite goes on the chosen member
// (the final when every member is kept).
export function groupChoices(entry, how, { left = 0, favorite = false, keep = {}, drop = {} } = {}) {
  const members = membersOf(entry);
  const chosen = how === "this" ? members[left] : members.at(-1);
  const [mine, others] = ROLES[how];
  const id = entry.group.id;
  const choices = members.map((member) => {
    const kept = how === "both" || (how !== "neither" && member === chosen);
    const role = member === chosen ? mine : others;
    const tags = (member.decision?.tags || []).filter((tag) => kept || tag !== "needs_fix");
    const extra = { ...(!kept ? drop : typeof keep === "function" ? keep(member) : keep), pair: { group: id, role } };
    return [member, kept ? "keep" : "delete", kept && favorite && member === chosen, tags, extra];
  });
  return [...choices.filter((choice) => choice[1] === "keep"), ...choices.filter((choice) => choice[1] === "delete")];
}

// The group's decision as the gateway's run list counts it: once every member has one, Keep (★ when any kept member
// is) when any member is kept, else Delete. Any other item's own decision.
export function unitDecision(entry) {
  if (!isStageGroup(entry)) return entry.decision;
  if (isHeld(entry)) return { verdict: "hold", favorite: false };
  const decisions = membersOf(entry).map((member) => member.decision);
  if (decisions.some((decision) => !decision)) return null;
  const kept = decisions.filter((decision) => decision.verdict === "keep");
  return kept.length ? { verdict: "keep", favorite: kept.some((d) => d.favorite) } : { verdict: "delete", favorite: false };
}

// The status line's words for a decided group ("Kept +ADetailer", "Kept both", "Neither kept"); null while a member
// is still to review.
export function groupDecided(entry) {
  const members = membersOf(entry);
  if (members.some((member) => !member.decision || memberNeedsReview(member))) return null;
  const labels = stageLabels(entry);
  const kept = members.map((member, i) => [member, labels[i]]).filter(([member]) => member.decision.verdict === "keep");
  const star = kept.some(([member]) => member.decision.favorite) ? "★ " : "";
  if (!kept.length) return t("core.neither_kept");
  if (kept.length === members.length) return `${star}${t(members.length === 2 ? "core.kept_both" : "core.kept_all")}`;
  return `${star}${t("core.kept_names", { names: kept.map(([, label]) => label.replace(/^\+/, "")).join(t("core.and")) })}`;
}
