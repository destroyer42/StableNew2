// RECIPES-3 RC-4 (gap G9): what the editor says when the PC's copy of a recipe moved on while it was open. Pure
// words and comparisons; the editor draws them.

const MAX_NAME = 60;
const FROM = { phone: "the phone", desktop: "the desktop" };

// "Updated from the desktop, 14:05" (what is known of who and when; "Updated on the PC" when neither is).
export function updatedLine(recipe) {
  const stamp = recipe?.updated_at ? new Date(recipe.updated_at) : null;
  const time = stamp && !Number.isNaN(stamp.getTime()) ? stamp.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
  const who = FROM[recipe?.source];
  return who || time ? `Updated${who ? ` from ${who}` : ""}${time ? `, ${time}` : ""}` : "Updated on the PC";
}

// The labels of what differs between two copies of a recipe: its name, and each field either holds that differs.
export function changedFields(mine, theirs, descriptors) {
  const label = (key) => (descriptors?.settings || []).find((spec) => spec.key === key)?.label || key.replace(/_/g, " ");
  const found = mine.name === theirs.name ? [] : ["Name"];
  const keys = new Set([...Object.keys(mine.values || {}), ...Object.keys(theirs.values || {})]);
  for (const key of keys) {
    if (JSON.stringify(mine.values?.[key]) !== JSON.stringify(theirs.values?.[key])) found.push(label(key));
  }
  return found;
}

// A name for a copy that no recipe of the form has yet: "Rain walk copy", then "Rain walk copy 2", and so on.
export function copyName(base, taken) {
  let named = "";
  for (let number = 1; number <= 50; number += 1) {
    const suffix = number === 1 ? " copy" : ` copy ${number}`;
    named = `${base.slice(0, MAX_NAME - suffix.length).trimEnd()}${suffix}`;
    if (!taken(named)) break;
  }
  return named;
}
