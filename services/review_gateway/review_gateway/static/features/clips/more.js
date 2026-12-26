// UXM-08: the settings a routine clip leaves alone, folded under "More settings" on Make a clip. Nothing is removed or
// changed: the fold says how many of them differ from their default, and this phone remembers whether it was open.

import { el } from "../../core/dom.js";
import { t } from "../../core/labels.js";

const STORE = "rg.clip_more";

const wasOpen = () => {
  try {
    return localStorage.getItem(STORE) === "1";
  } catch {
    return false; // private browsing
  }
};

// ``changed()`` is how many of the folded settings differ from their default; ``count()`` says it again.
export function moreSettings(nodes, changed) {
  const summary = el("summary", { hook: "clips.more" });
  const node = el("details", { class: "clip-more" }, [summary, ...nodes.filter(Boolean)]);
  node.open = wasOpen();
  const count = () => {
    const used = changed();
    summary.textContent = used ? t("clips.more_changed", { count: used }) : t("clips.more");
  };
  node.addEventListener("toggle", () => {
    try {
      localStorage.setItem(STORE, node.open ? "1" : "0");
    } catch {
      // private browsing: the fold opens closed next time
    }
  });
  node.addEventListener("input", count);
  node.addEventListener("change", count);
  count();
  return { node, count };
}
