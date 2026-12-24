---
id: motion.movie_clips
name: Movie clip mode
aliases: [mode, sequence, slideshow]
what: "How the list becomes one clip."
when: "Sequence: every picture becomes one frame, in list order. Slideshow: stills hold for their time, clips play in full, and neighbours can crossfade."
cost: "Time: not measured."
where: "PC: Movie Clips tab, Clip Settings."
settings:
  - id: motion.movie_clips.fps
    name: FPS
    what: "Frames per second of the finished clip. Higher plays faster with the same frames; lower stretches them over more time."
  - id: motion.movie_clips.codec
    name: Codec
    what: "The file type to write. Change it for another player or a smaller file, not to change the look."
  - id: motion.movie_clips.quality
    name: Quality
    what: "How hard the encoder works. The picture quality stays the same; slower makes a smaller file and takes longer."
  - id: motion.movie_clips.resolution
    name: Resolution
    what: "Frame size. Match first clip takes the size of the first item. Each item fits inside without stretching, with black bars where needed."
  - id: motion.movie_clips.transition
    name: Transition (s)
    what: "Length of the crossfade between slideshow items, in seconds. 0 cuts straight. At most half of the shortest item."
  - id: motion.movie_clips.still_seconds
    name: Still (s)
    what: "How long a still shows in a slideshow. Select stills and use Set for Selected to give them their own time."
  - id: motion.movie_clips.audio
    name: Music
    what: "Optional music. It is cut or padded with silence to the clip's length and fades out over the seconds you choose."
  - id: motion.movie_clips.music_volume
    name: Music volume (%)
    what: "Loudness of the music in percent of the file's own level, 0 to 200. 100 leaves it as it is."
  - id: motion.movie_clips.clip_audio
    name: Clip sound
    what: "Keeps each clip's own sound in a slideshow. Stills and silent clips get silence. Off: only the music is heard."
  - id: motion.movie_clips.clip_name
    name: Clip name
    what: "File name of the finished clip: letters, digits, dot, dash and underscore."
covers: ["tab:movie_clips"]
checked: "2026-12-24"
---
