// BACKEND-STATUS-PHONE: the Queue tab says what the PC's status bar says about Forge and ComfyUI. Read only: nothing
// here starts or stops an engine. The state is as old as the PC's last publish, which the header's "PC last seen" dates.

import { ageOf, backends } from "../../core/backends.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";

const line = (engine) => {
  const age = ageOf(engine.seen_at);
  const text = `${engine.name}: ${engine.state}${age ? ` · ${t("queue.engine_last_ran", { age })}` : ""}`;
  return el("p", { class: engine.problem ? "error" : "muted", hook: "backends.engine", text });
};

function rows() {
  const found = backends()?.engines || [];
  if (!found.length) return null;
  return el("section", { class: "run", hook: "backends.engines" }, [el("h3", { text: t("queue.section.engines") }), ...found.map(line)]);
}

export default {
  id: "backends",
  order: 89,
  sections: ["backend_status@30"],
  routes: [],
  start({ slots }) {
    slots.contribute("queue.rows", rows);
  },
};
