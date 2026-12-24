---
id: motion.movie_clips
name: Mode
what: 'Controls how the current list is assembled into the output clip. Sequence: every image becomes one frame, in list order. Slideshow: every item is a clip; stills hold for their duration, videos play in full, and neighbours can crossfade.'
where: 'PC: Movie Clips tab, Clip Settings.'
settings:
- id: motion.movie_clips.fps
  name: FPS
  what: Frames per second for the assembled clip. Higher values make playback faster and smoother if enough frames exist, while lower values stretch the same frame set over more time.
- id: motion.movie_clips.codec
  name: Codec
  what: Container or encoding target for the rendered clip. Change it for compatibility or file-size reasons rather than to alter the visual content itself.
- id: motion.movie_clips.quality
  name: Quality
  what: Encoder speed preset. Picture quality is held constant (CRF 16, BT.709); slower presets make smaller files for the same quality and take longer to export.
- id: motion.movie_clips.resolution
  name: Resolution
  what: Output frame size. Match first clip uses the first item's size; every item is fitted inside the frame without stretching (black bars where the shapes differ).
- id: motion.movie_clips.transition
  name: Transition (s)
  what: Crossfade length between neighbouring slideshow items, in seconds. 0 makes hard cuts. It may be at most half of the shortest item.
- id: motion.movie_clips.still_seconds
  name: Still (s)
  what: How long a still is shown in slideshow mode. Select stills in the list and use Set for Selected to give them their own duration.
- id: motion.movie_clips.audio
  name: Music
  what: Optional music track. It is cut or padded with silence to the movie's length and fades out over the chosen seconds.
- id: motion.movie_clips.music_volume
  name: Music volume (%)
  what: Level of the music track in percent of the file's own level (0-200). 100 leaves it as it is.
- id: motion.movie_clips.clip_audio
  name: Clip sound
  what: 'Keep each video''s own sound (slideshow mode). Stills and silent videos get silence; crossfades blend the sound too, and clip sound plus music is held below clipping. Off: only the music track is heard.'
- id: motion.movie_clips.clip_name
  name: Clip name
  what: File name of the assembled movie (letters, digits, dot, dash and underscore).
draft: true
checked: '2026-12-23'
---
