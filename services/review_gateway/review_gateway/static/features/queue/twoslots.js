// FARM-2B-3: "Use both computers at the same time", as the PC's Mac window has it. The PC says whether it is on, whether it
// may be turned on, and why not. ``button`` is queue.js's own: it asks the PC and is off while the PC is away.

import { el } from "../../core/dom.js";
import { withInfo } from "../../core/helpinfo.js";

export function twoSlots(state, button) {
  if (!state) return null;
  const stuck = !state.on && !state.available;
  return el("section", { class: "run", hook: "queue.two-slots" }, [
    withInfo(
      el("p", { hook: "queue.two-slots-state", text: `Use both computers at the same time: ${state.on ? "on" : "off"}` }),
      "queue.two_slots",
    ),
    state.reason ? el("p", { class: "muted", hook: "queue.two-slots-reason", text: state.reason }) : null,
    button(state.on ? "Turn off" : "Turn on", state.on ? "two_slots_off" : "two_slots_on", null, {
      hook: "queue.two-slots-switch",
      ...(stuck ? { disabled: "" } : {}),
    }),
  ]);
}
