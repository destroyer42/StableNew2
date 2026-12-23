// PHONE-UPLOAD: Create > Send a file to the PC, and the same panel where a form offers it (core/uploads.js). Sending
// queues nothing: a picture joins the pictures to start from, a clip joins the PC's Motion Library.

import { refreshSection } from "../../core/catalog.js";
import { bus } from "../../core/bus.js";
import { el, show } from "../../core/dom.js";
import { card } from "../../core/kit/card.js";
import { t } from "../../core/labels.js";
import { route } from "../../core/router.js";
import { loadScopes } from "../../core/session.js";
import { uploadEntry, uploadPurposes } from "../../core/uploads.js";
import { uploadPanel } from "./panel.js";

const PAGE = "#/create/upload";
const note = (text) => el("p", { class: "muted", text });

// No card until the PC takes files.
function createCard() {
  refreshSection("uploads"); // "catalog:changed" draws Create again
  if (!uploadPurposes().length) return null;
  return {
    id: "upload",
    order: 67,
    hook: "create.upload",
    title: t("upload.title"),
    summary: t("upload.summary"),
    reason: "",
    open: () => (location.hash = PAGE),
  };
}

const limits = (entry) =>
  entry.purpose === "start_picture"
    ? t("upload.limit_picture", { min: entry.min_side })
    : t("upload.limit_video", { mb: Math.floor(entry.max_bytes / 1024 ** 2), seconds: entry.max_seconds });

// A picture is ready for the clip form. A drag clip or mask is chosen in that form, so it has no button here.
const makeClip = (item) => bus.emit("item:suggest", { item, action: "make_video", open: true });

async function showPage(view) {
  await loadScopes();
  await refreshSection("uploads");
  if (!view.alive()) return;
  const entries = uploadPurposes();
  if (!entries.length) return show(t("upload.title"), true, note(t("upload.none")));
  show(
    t("upload.title"),
    true,
    note(t("upload.intro")),
    ...entries.map((entry) =>
      card(
        { title: t(`upload.purpose.${entry.purpose}`), hook: `upload.card-${entry.purpose}` },
        note(`${t(`upload.about.${entry.purpose}`)} ${limits(entry)}`),
        uploadPanel(entry, entry.purpose === "start_picture" ? makeClip : null),
      ),
    ),
  );
}

export default {
  id: "upload",
  order: 81,
  routes: [{ pattern: "#/create/upload", tab: "create", render: (params, view) => showPage(view), back: () => "#/create" }],
  start({ bus, slots }) {
    slots.contribute("create.cards", createCard);
    bus.on("catalog:changed", (name) => name === "uploads" && location.hash === "#/create" && route());
    bus.on("upload:wanted", ({ purpose, host, use }) => {
      const entry = uploadEntry(purpose);
      if (entry) host.replaceChildren(uploadPanel(entry, use));
    });
  },
};
