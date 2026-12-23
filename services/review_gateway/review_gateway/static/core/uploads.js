// PHONE-UPLOAD: where a form offers to send a file from this phone. The code that sends (features/upload) is loaded on
// the first tap: "upload:wanted" asks it to fill the spot. What may be sent is the PC's "uploads" section; without it
// (an older PC or gateway), or without the queue grant, nothing is offered.

import { bus } from "./bus.js";
import { refreshSection, section } from "./catalog.js";
import { el } from "./dom.js";
import { button } from "./kit/button.js";
import { t } from "./labels.js";
import { canQueue } from "./session.js";

const PURPOSES = ["start_picture", "drag_video", "mask_video"];

// What this phone may send now, as the PC's section has it: [{purpose, media_types, max_bytes, ...}].
export const uploadPurposes = () =>
  canQueue() ? (section("uploads")?.body?.purposes || []).filter((entry) => PURPOSES.includes(entry.purpose)) : [];
export const uploadEntry = (purpose) => uploadPurposes().find((entry) => entry.purpose === purpose) || null;

// ``use`` is given the item (a picture of the lists, or a movement of the Motion Library) when "Use it" is tapped.
export function uploadSpot(purpose, use) {
  const host = el("div", { hook: `upload.spot-${purpose}` });
  const open = button({
    text: t(`upload.spot.${purpose}`),
    hook: `upload.open-${purpose}`,
    onClick: () => bus.emit("upload:wanted", { purpose, host, use }), // the panel takes the button's place
  });
  host.append(open);
  const draw = () => (host.hidden = !uploadEntry(purpose));
  draw();
  refreshSection("uploads").then(draw);
  return host;
}
