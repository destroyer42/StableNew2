# PHONE-UX-32: phone notifications, decision paper

**What it takes.** Web Push. The owner taps a button in the installed app to allow notices. `sw.js` then subscribes, and the browser returns an endpoint at its maker's push service (Google FCM for Chrome, Apple's `web.push.apple.com` for iPhone). The gateway stores the endpoint. Whoever holds the VAPID private key sends an encrypted message there over HTTPS. The worker shows a fixed text ("Run finished" or "Needs you"), and a tap opens To Rate. `sw.js` has no `push` handler today.

**What it changes.** RG-100 says Immich is the gateway's only outbound application connection. Push adds an internet call from the gateway (the PC still starts every sync). The firewall already accepts TCP 443 out (for Tailscale), so no rule changes. The RG-100 boundary text changes instead. Proxmox cannot limit 443 by host name, so the code must keep a fixed list of push hosts. What leaves the network: the endpoint, the time, and an encrypted one-byte code. No content. Google or Apple learns only when a notice is sent.

**Options**
- **A. The gateway sends.** Keys and subscriptions stay on the gateway. Cost: about 3 small packages. Risk: an attacker who took over the gateway could send pushes, and the boundary text needs the owner's yes.
- **B. The PC sends.** Keys on the PC, and the subscription synced back to it. Cost: A plus a sync schema change. Risk: the authority gets an internet dependency, and nothing is sent while the PC is off.
- **C. No outside service.** Notices only while the app is open, or self-hosted ntfy on the gateway over Tailscale (Android app). Cost: none, or a second app plus battery use. Limit: a closed app gets nothing, and ntfy on iPhone relays through Apple anyway.

**iPhone vs Android.** Android works in a Chrome tab or installed, and delivery is reliable. iPhone needs iOS 16.4 or later, the app on the Home Screen, and permission from a tap. Every push must show a notice.

**Recommendation: A**, with fixed codes, one push per event and a quiet setting.
1. **NOTIFY-BOUNDARY:** amend RG-100 and the runbook, with the owner's approval.
2. **NOTIFY-GATEWAY:** VAPID keys, a subscription store, a sender limited to the push hosts, rate limits.
3. **NOTIFY-PHONE:** the permission button, the `push` and `notificationclick` handlers, and the same on/off setting on the phone and in PC Settings.
