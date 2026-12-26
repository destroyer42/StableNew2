// PHONE-UX-18B: Create > From a picture or clip: pick one, then what to do with it. Nothing here is a form of its own:
// each choice opens the flow that its button on the item opens ("item:suggest"), which also says what happens with
// the PC away. A choice that cannot run on this item is greyed and says why; none is left out.

import { refreshSection, section, actionLabel, unavailableText } from "../../core/catalog.js";
import { bus } from "../../core/bus.js";
import { closeSheet, el, sheet, show } from "../../core/dom.js";
import { actionCard } from "../../core/kit/card.js";
import { t } from "../../core/labels.js";
import { mediaUrl } from "../../core/media.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { firstStartPage, startGrid } from "../../core/startpictures.js";
import { key } from "../../core/store.js";
import { uploadSpot } from "../../core/uploads.js";

const KINDS = "image,video";
const FIXES = ["fix_face", "fix_hands", "fix_both"];

const isClip = (item) => item.kind === "video";
const note = (text) => el("p", { class: "muted", text });

// First on Create: it starts from what is already there.
export const itemCard = () => ({
  id: "item",
  order: 60,
  hook: "create.item",
  title: t("create.item.title"),
  summary: t("create.item.summary"),
  reason: canQueue() ? "" : t("create.needs_queue"),
  open: () => (location.hash = "#/create/item"),
});

// {family, actions} the PC's lanes name for this picture's model, or null: a picture in no lane is checked by the PC.
function cannot(item) {
  if (item.unavailable) return item.unavailable;
  for (const lane of section("lanes")?.body?.lanes || []) {
    const listed = (lane.items || []).find((entry) => key(entry) === key(item));
    if (listed) return listed.unavailable || null;
  }
  return null;
}

// What can be done with ``item``, in one order for pictures and clips: {action, title?, summary, reason}.
function choices(item) {
  const clip = isClip(item);
  const blocked = cannot(item);
  const fixes = FIXES.map((action) => ({
    action,
    summary: t(`create.item.${action}`),
    reason: clip ? t("create.item.pictures_fix") : blocked?.actions.includes(action) ? unavailableText(blocked) : "",
  }));
  const again = clip
    ? { action: "rerun_clip", summary: t("create.item.again_clip"), offered: section("engines")?.body?.engines?.length }
    : { action: "replay_job", summary: t("create.item.again_picture"), offered: section("replay")?.body?.actions?.includes("replay_job") };
  // Left out only while this PC or gateway does not know it: then the list is as it was.
  const use = section("use_picture")?.body
    ? [{ action: "use_picture", summary: t("create.item.use_picture"), reason: clip ? t("create.item.pictures_use") : "" }]
    : [];
  const eyes = section("fix_eyes")?.body?.offered
    ? [{ action: "fix_eyes", summary: t("create.item.fix_eyes"), reason: clip ? t("create.item.pictures_fix") : "" }]
    : [];
  const move = clip ? "continue_clip" : "make_video";
  return [
    ...use,
    ...fixes,
    ...eyes,
    { action: "prompt_edit", summary: t("create.item.prompt_edit"), reason: clip ? t("create.item.pictures_prompt") : "" },
    { action: move, summary: t(`create.item.${move}`), reason: "" },
    { ...again, title: t("create.item.again"), reason: again.offered ? "" : t("create.item.no_again") },
  ];
}

function openChoices(item) {
  const heading = t(isClip(item) ? "create.item.with_clip" : "create.item.with_picture");
  const card = ({ action, title, summary, reason }) =>
    actionCard({
      title: title || actionLabel(action),
      summary,
      reason,
      hook: `create.do-${action}`,
      open: () => {
        closeSheet(); // the flow opens its own sheet or screen
        bus.emit("item:suggest", { item, action, open: true });
      },
    });
  sheet(
    el("div", { class: "from-head" }, [el("img", { src: mediaUrl(item, "thumb"), alt: "" }), el("h2", { text: heading })]),
    el("div", { class: "from-choices", role: "group", "aria-label": heading, hook: "create.choices" }, choices(item).map(card)),
    el("div", { class: "sheet-actions" }, [el("button", { type: "button", text: t("core.close"), onclick: closeSheet, hook: "create.choices-close" })]),
  );
}

const tile = (item, index) =>
  el(
    "button",
    {
      type: "button",
      class: "clip-pick from-pick",
      hook: "start.pick",
      "aria-label": t(isClip(item) ? "create.item.tile_clip" : "create.item.tile_picture", { n: index + 1 }),
      onclick: () => openChoices(item),
    },
    [
      el("img", { src: mediaUrl(item, "thumb"), alt: "", loading: "lazy" }),
      isClip(item) ? el("span", { class: "from-kind", text: t("create.item.clip") }) : null,
    ],
  );

export async function showFromItem(view) {
  const heading = t("create.item.title");
  const say = (text) => view.alive() && show(heading, true, note(text));
  say(t("create.item.looking"));
  await loadScopes();
  if (!canQueue()) return say(t("create.needs_queue"));
  const offers = ["engines", "replay", "lanes", "use_picture", "paint_part", "fix_eyes"].map((name) => refreshSection(name)); // what can run, and why not
  let page;
  try {
    [page] = await Promise.all([firstStartPage(KINDS), ...offers]);
  } catch {
    return say(t("create.item.unreachable"));
  }
  if (!view.alive()) return;
  show(heading, true, note(t(page.items.length || page.next ? "create.item.pick" : "create.item.empty")), uploadSpot("start_picture", openChoices), ...startGrid(KINDS, page, tile));
}
