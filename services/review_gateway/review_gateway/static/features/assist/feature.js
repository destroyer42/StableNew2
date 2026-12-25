// PHONE-CONTROL P7: AI help under a settings form. "What next?" under every form about a picture or clip, "Suggest"
// in the prompt editor. The answer fills the form it was asked from; nothing is queued until the owner does.

import { canQueue } from "../../core/session.js";
import { assistTools } from "./assist.js";

export default {
  id: "assist",
  order: 87, // after the other form.tools contributors (Recipes comes first under a form)
  serves: ["form.tools@item"],
  start({ slots }) {
    slots.contribute("form.tools", (context) => (canQueue() ? assistTools(context) : null));
  },
};
