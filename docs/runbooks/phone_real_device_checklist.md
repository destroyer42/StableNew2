# Phone: checks only a real phone can make

The phone tests run a headless browser with a made-up screen. Run this list on the owner's phone after deploying a
change to the phone app's layout, gestures or offline behaviour. Note the date, the version from **Settings > About** and
any line that failed. To open Settings, tap **Settings** at the bottom of the Review tab.

1. **Screen numbers.** Open a run, wait for its first picture, then Settings > This screen > **Copy**; paste the line.
2. **Install.** Chrome > menu > Install app; the icon opens it with no address bar, and This screen says installed app.
3. **Safe areas.** In the installed app nothing sits under the camera cut-out, the status bar or the gesture bar.
4. **Swipes and system Back.** Swipe right and left from near the screen edges and from mid-picture; note any Back.
5. **Back with a sheet open.** Open a sheet, then use the system Back gesture; note whether it closed only the sheet.
6. **Undo within reach.** After a decision, Undo can be tapped with the thumb of the hand holding the phone.
7. **Clip playback.** A clip starts by itself, loops, stays muted, and its scrub bar moves without deciding anything.
8. **Vibration.** Each decision gives one short buzz (with vibration on in the phone's settings).
9. **No signal.** In airplane mode decide on a few loaded pictures; "unsent" shows, then clears when signal returns.
10. **Offline open.** Close the app fully and open it in airplane mode; it opens and shows the app rather than a browser error page.
11. **Time to the first picture.** Compare home Wi-Fi with mobile data: close the app, reopen it, open a run, copy.
12. **Connection path.** With the app open, on the Proxmox host run `pct exec 120 -- tailscale status`; note whether the
    phone's line says `direct` or `relay` (the
    [Direct Tailscale path note](proxmox_review_gateway_setup.md#open-items) explains a relay).
