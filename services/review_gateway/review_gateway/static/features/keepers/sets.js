// PHONE-UX-31: which items are variations of one request, and what a choice decides. Pure: no page, no storage.
// A set is the pictures of one run list that the PC describes as the same prompt pack, prompt number, model and stage
// path (``info``). A rework or a result beside its original is not a variation, and neither is a clip (clip groups have
// their own screen). The phone never guesses a set from names or times.

import { groupChoices, isHeld, isStageGroup, membersOf } from "../../core/groups.js";

export const PAGE = 4;

export function setKey(item) {
  const info = item.info;
  if (item.kind !== "image" || !info?.pack || !info.prompt_number || item.group?.kind === "parent") return "";
  return JSON.stringify([info.pack, info.prompt_number, info.model_name || info.model || "", info.stage_path || ""]);
}

// The members of ``item``'s set still to decide, in the list's order; fewer than two is no set. A member held in a lane
// waits there and is left out.
export function setOf(list, item, needsReview) {
  const key = setKey(item);
  const open = (other) => needsReview(other) && !isHeld(other);
  if (!key || !open(item)) return [];
  const found = list.filter((other) => setKey(other) === key && open(other));
  return found.length > 1 ? found : [];
}

export const pagesOf = (members) =>
  Array.from({ length: Math.ceil(members.length / PAGE) }, (_, at) => members.slice(at * PAGE, (at + 1) * PAGE));

// The decideUndoably choices: the marked ones are kept, every other is deleted, Keeps first. A variation with stage
// versions is kept as its final, the earlier versions set aside.
export function choicesFor(members, marked) {
  const choices = members.flatMap((entry) => {
    const keep = marked.has(entry);
    if (isStageGroup(entry)) return groupChoices(entry, keep ? "final" : "neither");
    const [item] = membersOf(entry);
    const tags = (item.decision?.tags || []).filter((tag) => keep || tag !== "needs_fix");
    return [[item, keep ? "keep" : "delete", false, tags]];
  });
  return [...choices.filter((choice) => choice[1] === "keep"), ...choices.filter((choice) => choice[1] === "delete")];
}
