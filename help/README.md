# Help pages

One page per thing in the app. The PC shows a page's short text when the pointer rests on a control; the phone shows the same
text behind the info button. Both read the files here, so a text is changed in one place.

## Writing rules

1. Start with what a person sees: "Reduces flicker", not "Applies optical flow".
2. Plain words, short sentences. A technical word is explained once, on its own page.
3. `when` starts with the problem: "Turn this on when ...", and says when not to.
4. Say what gets better and what gets worse together: "Raise it to ..., lower it if ...".
5. No number without a source. A time or a percentage needs a row under `measured`, with how it was measured and the date. "Not
   measured" is a good answer.
6. Do not repeat a default or a limit. `facts` names it, and the app adds the line from its own code.
7. Say first when a setting acts differently per model. Say what "experimental" means for the reader.
8. These pages are public: tools and settings only. No reports by path, no people, no descriptions of pictures.

## Changing a page

The fields are in [the schema](../docs/schemas/stablenew.help-page.v1.json). Below the header come `##` headings, paragraphs, `-`
lists, bold and links, nothing else. A page is at most 4 KB, all pages together 250 KB. Then run
`python tools/help_wiki.py build`: it writes the phone's copy and the list below, and checks every page.

## Pages

<!-- pages:begin (python tools/help_wiki.py build) -->

- [Clip upscale](video/clip_upscale.md): Doubles the width and height of a finished clip.
- [Deflicker](video/deflicker.md): Reduces quick changes in brightness from one frame to the next in a finished clip.
- [Finishing a clip](video/finishing.md): Optional steps after a clip is made. They change its size, flicker, smoothness, length or loop, not what happens in it.
- [Smoothing](video/smoothing.md): Draws extra frames between the existing ones, so the clip plays at a higher frame rate.

<!-- pages:end -->
