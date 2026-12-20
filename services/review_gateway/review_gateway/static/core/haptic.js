// PHONE-UX-19D: the short buzz for a decision made or a picture picked by a long press, off in Settings.

import { vibrates } from "./prefs.js";

export function buzz() {
  if (vibrates() && navigator.vibrate) navigator.vibrate(15);
}
