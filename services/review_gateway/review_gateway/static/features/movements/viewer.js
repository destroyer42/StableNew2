// One movement full screen: its looping preview takes at least three quarters of the height under the header, then one
// thin row (name, length, rate, where it came from). A tap plays or pauses. Other features add their own row of buttons
// under it (Follow this ▸, PM-3) through the "movement.tools" slot; with none there is no second row.

import { el, show } from "../../core/dom.js";
import { clipPreload, startsItself } from "../../core/media.js";
import { slots } from "../../core/slots.js";
import { canQueue, loadScopes } from "../../core/session.js";
import { refreshSection } from "../../core/catalog.js";
import { NAME, find, lengthText, mediaUrl, originText, rateText } from "./model.js";

function picture(movement) {
  const preview = mediaUrl(movement.preview);
  const poster = mediaUrl(movement.poster);
  if (preview) {
    const video = el("video", { class: "movement-picture", src: preview, loop: "", playsinline: "", preload: clipPreload(), "aria-label": movement.name });
    if (poster) video.setAttribute("poster", poster);
    video.muted = true;
    video.autoplay = startsItself();
    video.dataset.loop = video.autoplay ? "on" : "off";
    video.addEventListener("click", () => {
      const paused = video.dataset.loop === "on"; // what the page wants, not what a stalled video reports
      video.dataset.loop = paused ? "off" : "on";
      if (paused) video.pause();
      else video.play().catch(() => {});
    });
    return video;
  }
  if (poster) return el("img", { class: "movement-picture", src: poster, alt: movement.name, draggable: "false" });
  return el("p", { class: "muted movement-none", text: "No preview yet. The PC makes it when it is not busy." });
}

export async function showMovement(id, view) {
  await loadScopes();
  if (!view.alive()) return;
  const nothing = (text) => show("Movement", true, el("p", { class: "muted", text }));
  if (!canQueue()) return nothing("This phone may not queue work on the PC.");
  if (!find(id)) await refreshSection(NAME, 0);
  if (!view.alive()) return;
  const movement = find(id);
  if (!movement) return nothing("The PC does not list this movement any more.");
  const facts = [movement.name, lengthText(movement), rateText(movement), originText(movement)].filter(Boolean);
  const tools = slots.render("movement.tools", { movement });
  const node = el("div", { class: "triage movement" }, [
    el("div", { class: "stage" }, [picture(movement)]),
    el("p", { class: "movement-info", text: facts.join(" · ") }),
    tools.length ? el("div", { class: "movement-tools" }, tools) : null,
  ]);
  show(movement.name, true, node);
}
