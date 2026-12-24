---
id: faces.instantid.strength
name: InstantID strength
aliases: [face, identity, keypoints]
what: "How strongly the face picture pulls the face toward that person."
when: "Raise it if the face does not look like them; lower it if the picture looks stiff or forced."
cost: "Effect of a change: not measured."
settings:
  - id: faces.instantid.keypoints
    name: Keypoints strength
    what: "How strongly the eyes, nose and mouth are held where they are in the face picture."
    when: "Lower it if the head copies the face picture's angle too closely."
  - id: faces.instantid.keypoints_window
    name: Keypoints window
    what: "From which point to which of the run the keypoints steer, as a share from 0 to 1."
    when: "A later end holds the face's layout longer and leaves the model less freedom."
where: "PC: ControlNet units, InstantID. Phone: Create, the face settings."
related: [faces.adetailer, image.cfg]
checked: "2026-12-24"
---

InstantID reads the face picture twice: for who it is, and for where the eyes, nose and mouth are. Its settings were checked
at a low CFG; the app suggests that value but does not change your CFG by itself.
