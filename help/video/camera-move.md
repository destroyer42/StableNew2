---
id: video.camera_move
name: Camera move
aliases: [camera, dolly, truck, zoom, pan, uni3c]
what: "Makes the camera travel in a new clip: dolly in or out, or truck left or right, with how far and how fast."
when: "Pick the Camera move engine when you want the view to travel. For a person who moves, use another engine."
cost: "Time: not measured in the app. The PC first draws a guide on its processor, then makes the clip."
watch_out: "Rated on two pictures only, in a trial. Truck right, speeds above 1 and words in the picture are untried."
where: "PC: Video Workflow, Engine: Wan2.2 camera move. Phone: Make a clip, choose that engine."
related: [video.workflow]
checked: "2026-12-26"
covers: ["workflow:wan22_i2v_a14b_camera_v1"]
---

## The three settings

Camera move: dolly moves the camera closer or farther, truck moves it sideways. The camera does not turn.

How far: 1 is the distance the trial used. Empty takes the usual, 1 for dolly and 0.65 for truck. The most is 1 for
dolly in, 2.5 for dolly out and 0.65 for truck. Farther cuts off the head or pushes the person out of the frame.

How fast: 1 moves over the whole clip. 2 gets there halfway and then holds.

## Truck right

The engine did not follow a move to the right. The PC mirrors the picture, moves left and mirrors the finished clip
back. Left and right in your prompt swap for this move. If the picture has words or a sign, check that they can still be
read.

## What it needs

The Uni3C model file in ComfyUI's model_patches folder, and the Depth Anything V2 Small model. The app downloads neither.
