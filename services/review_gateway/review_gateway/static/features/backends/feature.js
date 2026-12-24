// BACKEND-STATUS-PHONE: the Queue tab says what the PC's status bar says about Forge and ComfyUI. Read only: nothing
// here starts or stops an engine. The state is as old as the PC's last publish, which the header's "PC last seen" dates.

import { ageOf, backends, SECTION } from "../../core/backends.js";
import { refreshSection } from "../../core/catalog.js";
import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";
import { canQueue, loadScopes } from "../../core/session.js";

// Both screens that show it need the queue grant; a read before pairing would only be refused.
async function sync() {
  await loadScopes();
  if (canQueue()) await refreshSection(SECTION, 30000);
}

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
  routes: [],
  start({ bus, slots }) {
    slots.contribute("queue.rows", rows);
    slots.contribute("home.prepare", () => void sync());
    bus.on("app:started", sync);
    bus.on("app:refresh", sync);
  },
};
