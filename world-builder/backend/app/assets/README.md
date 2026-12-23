# Worlds, assets and stories

Four kinds of image, each rendered by one model, always in the world's style.
Every model goes through Runware with one key: OpenAI GPT-Image-2.6 Sunburst
(`gpt-image-sunburst`) or Flare (`gpt-image-flare`), Google Nano Banana 2.1
(`nano-banana`, the default), or FLUX 3 Image (`flux-3`) or FLUX 3 Image Klein
(`flux-3-klein`). Older names (`openai`, `gemini`, `runware`) stay in old files
only as a record: a piece saved with one falls back to the default model.


| Type | What it renders | References are treated as |
| --- | --- | --- |
| `character` | One wide 3:1 turnaround sheet on white: front, three-quarter and back views, full body, then a close-up of the face on the right | inspiration (uploads) |
| `object` | Turnaround sheet: front isometric and side views on white | inspiration (uploads) |
| `location` | One wide 3:1 panorama of the empty place, no figures | inspiration (uploads) |
| `final` | A shot's frame | the scene's assets as designs to reproduce faithfully |

An asset is created as just a name and a description, with no images. Its
images are **variations**, each with a name, and one is **preferred** (the
first one made, until another is picked):

- Characters and objects take any named variation (new clothes, older, broken,
  dirty...). The first is drawn from the description; later ones from the
  preferred image, as the design to keep, plus what the variation says changes.
- A location works the same way, except that its first image is always its
  `panorama`: one wide 3:1 image of the whole place (3072×1024 with the GPT
  models and FLUX 3 Klein; 21:9 with Nano Banana and FLUX 3 Image, which have no 3:1), drawn from the description,
  with its details spread across the full width so a final frame can be framed
  on any part of it. Its other variations are named and described freely
  (night, after the storm...), drawn from the preferred image (the star) as the
  same empty place, and stay panoramas, so any of them can be deleted. A final frame is told a location reference is a
  panorama and to frame the shot on the part that fits.
- Locations made before panoramas keep their first variation (`establishing`),
  and old views (`reverse`, `detail`) keep working in frames. Regenerating the
  preferred one renders it as a panorama, and regenerating all renders it first
  and the rest from it, so one "Regenerate all" converts a location.

Any variation can be regenerated, or all of them at once (the preferred image
first), from the asset's current description and the
reference images it was made with. Uploads added before an asset has an image
wait on the asset (`references` in `world.json`) and go to its first one.

- `prompt_manager.py`: prompt text (style presets, framing per type, location camera, reference clauses). No I/O.
- `generation.py`: provider calls and writing files.
- `worlds.py`: creating, renaming and deleting worlds, and reading and writing their `world.json`.
- `library.py`: assets, their variations and the preferred one, in `world.json`.
- `story.py`: pieces: their `script.fountain` and `piece.json`, clips, the Check, versions, and converting older episodes.
- `fountain.py`: reading Fountain screenplays, the app's hidden notes, the linter and the preview. No I/O.
- `sync.py`: carrying scene and shot ids from the saved script to an edited one, and the change summary. No I/O.
- `tagging.py`: tags and readiness questions from TypeSafe's Jev model, as small yes/no questions.
- `gemini.py`: a clip's or scene's asset list (missing assets, what to build elsewhere) from Google's Gemini.
- `video.py`: clip videos (Runware MAGI-2) from reference images, and their prompt.

The HTTP API is in `app/routers/`. The keys (`RUNWARE_API_KEY` for every render,
`JEV_API_KEY` and `GEMINI_API_KEY` for the Check) go in `backend/.env`.

## Files

There is no database: the JSON and Fountain files are the store.

```text
data/assets/
└── <world>/
    ├── world.json                the style, and every character, location and object
    ├── references/               uploaded reference images, kept for regenerating
    ├── characters/
    ├── locations/
    ├── objects/
    └── pieces/
        └── <piece>/
            ├── script.fountain   the screenplay: every word, the order, and (in hidden notes) ids and tags
            ├── piece.json        type, aspect ratio, model, each shot's frame and each clip's length, video and check
            ├── shots/            the shots' frames (and the videos of shots from before clips)
            ├── clips/            the clips' videos
            └── .versions/        the script before each save, reprocess or restore
```

New files are named `{uuid8}-{name}-{variation}` (final frames: `{uuid8}-{shot id}-final`; clips:
`{uuid8}-{clip id}-clip`). Every
render gets a new uuid, so nothing is overwritten. New renders are JPEG (older
OpenAI ones are PNG); assets are 2K, final frames 1K (the video models upscale them).

The files decide what exists: an image that no `world.json` or `piece.json`
entry points at is an orphan and is never shown. Removing an asset, a variation
or a shot, or regenerating anything, only changes those files; the images and
videos stay on disk. Deleting a world or a piece moves its folder into a
hidden `.deleted/` folder beside it.

## world.json

```json
{
  "style": "Hand-painted watercolour storybook style...",
  "characters": [{
    "name": "fox_hero",
    "description": "A young red fox in a green scarf.",
    "preferred": "young",
    "variations": [
      {"name": "young", "description": "", "provider": "gpt-image-sunburst", "image": "1a2b3c4d-fox_hero-young.jpg",
       "references": ["9f8e7d6c-fox_hero-young-ref1.png"]},
      {"name": "older", "description": "Twenty years older, grey muzzle.", "provider": "nano-banana",
       "image": "5e6f7a8b-fox_hero-older.jpg", "references": []}
    ]
  }],
  "locations": [{"name": "night_market", "description": "...", "variations": [
    {"name": "panorama", "...": "..."}, {"name": "night", "description": "After dusk, lanterns lit.", "...": "..."}
  ]}],
  "objects": []
}
```

A world from before `world.json` gets one on its first read: the style from
its `style.txt` (which is then no longer used) and, for each asset name, its
newest file as its one variation (`original`, or `establishing` for a
location), preferred. Nothing on disk is renamed or removed. A `world.json`
without `preferred` reads its first variation as preferred.

Worlds are isolated: assets never move between them. Renaming an asset updates
the tags that name it in every script; its files keep their names.

## Pieces: script.fountain and piece.json

A piece is a **video** piece (clips of up to 30 seconds) or a **still** piece
(one picture per shot: an illustrated book, slides). Its script is a plain
[Fountain](https://fountain.io) screenplay, the source of truth for the story,
with no rules of the app's own: a title page (`Title:`, `Synopsis:`), sections
(`# ...`), scene headings (`INT. KITCHEN - DAY`, or any line starting with a
period: one place and time), synopses (`= ...`, a scene's summary), action and
dialogue. **Each action paragraph is a shot**, and the dialogue after it
belongs to it. In a video piece, the deepest sections are its **clips**: each
is one video of everything under it, to the next section (shots above the first
section belong to the first clip; a piece with no section is one clip). Writers
never see ids: the app keeps what it needs in a note of its own at the end of
each section, heading and shot, hidden in the editor and written back on save:

```text
# The arrival [[wb: id=c41b07]]

INT. KITCHEN - DAY [[wb: id=k7q2d8; loc=kitchen]]

= Mara finds the lantern still warm.

Wide, low angle. Mara steps in and stops at the table. [[wb: id=a3f9c2; chars=mara; objs=lantern]]

MARA
(whispering)
Who lit this?
```

`loc`, `chars` and `objs` are tags: `name` for an asset's preferred image,
`name:variation` for a specific one (`fox_hero:older`). A key that is there
but empty means "tagged, nothing in it"; a missing one means "not tagged yet".
Keys from older versions (`dur`, `type`) are read and dropped on the next save.

`piece.json` holds only what a screenplay cannot:

```json
{
  "type": "video",
  "aspect_ratio": "landscape",
  "final_provider": "nano-banana",
  "shots": {"a3f9c2": {"final": "shots/3a4b5c6d-a3f9c2-final.jpg", "final_hash": "...", "keyframe": true,
                       "tags_manual": false, "check": {"hash": "...", "missing": ["Camera angle"]}}},
  "scenes": {"k7q2d8": {"tags_manual": false, "check": {"hash": "...", "assets": {}}}},
  "clips": {"c41b07": {"duration": 12, "video": "clips/9a8b7c6d-c41b07-clip.mp4", "video_hash": "...",
                       "check": {"hash": "...", "at": "...", "missing": ["Camera"], "assets": {}, "warnings": []}}}
}
```

- **Saving** (`PUT .../pieces/{piece}/text`) takes the script as the editor
  shows it and calls no model. `sync.py` matches its scenes and shots to the
  saved ones: identical shots, then similar ones (an edit keeps the id, so the
  frame stays linked and is flagged stale), then shots moved elsewhere. A shot
  rewritten beyond recognition is a new one. A section keeps its id (and so its
  clip's length, video and check) when most of its shots are the same, else when
  its title is. The previous file goes to `.versions/`. `POST .../preview` says
  what a save would change, without saving.
- **Check** (`POST .../clips/{clip}/check` in a video piece, `POST
  .../scenes/{scene}/check` in a still one) runs right before generating, two
  models at once:
  - TypeSafe's Jev (System One API, `JEV_API_KEY`, pinned to `jev-1.14.0`;
    `JEV_MODEL` changes it), with only yes/no and pick-one questions, all sent at
    the same time: each scene's one location (a pick-one), each shot's
    characters and objects (one yes/no per asset of the world, a pick-one for the
    variation when an asset has several), and what the text does not say yet: a
    clip is asked who or what is seen, what happens, framing and camera; each
    shot of a still piece framing, camera angle, who or what is seen and emotion
    (only on a shot with a character or dialogue). A yes is a probability of 0.5
    or more. It never suggests values. It only adds tags: a shot keeps every tag
    it has, a scene that has a location keeps it, and tags set by hand (`PATCH
    .../shots/{shot}`, `PATCH .../scenes/{scene}`) are not touched again.
  - Google's Gemini (`gemini-3.5-flash-lite`, `GEMINI_MODEL` changes it), called
    over HTTP on its OpenAI-compatible endpoint with `GEMINI_API_KEY`, reads the
    clip's or scene's Fountain with the world's asset list and returns the
    characters, locations and objects the text shows that the world lacks, and
    what the video or image model should not make, to build in the edit:
    voice-over and dialogue lines, on-screen text, motion graphics, real
    footage, music and sound effects.

  The result is kept with a hash of the text it read; it counts only while the
  text is the same. If one model fails, the other's answer is kept with a
  warning. A clip renders only with a current check (409 otherwise).
- **Reprocess** (`POST .../reprocess`) reads the file as it is on disk (after
  editing it in another app) and gives ids to the sections, scenes and shots it
  added. Nothing else changes.
- **Stale**: `final_hash` is the shot's fingerprint (scene heading, summary
  and locations, the shot's action and tags; not dialogue) when its frame was
  made, and `final_ratio` the piece's aspect ratio then; a different one of
  either now means the frame is out of date. A clip's `video_hash` is what it was
  made from: its text without dialogue, its length and its references; a change
  to any of them flags the video. Renaming or deleting an asset rewrites the
  tags in every script (a renamed character's dialogue cues too) without making
  frames or clips stale: the asset is the same one.
- **Unknown tags**: a tag naming an asset the world does not have is listed in the piece's `unknown_tags` (its
  scene or shot, field and name), apart from the script's `problems` (who speaks without being a character).
- **Unlinked**: a shot's or clip's entry stays in `piece.json` when it leaves
  the script, so restoring an older version (`POST .../versions/restore`) links
  its files again.
- **Older episodes**: an `episodes/` folder is renamed `pieces/` and each
  `episode.json` `piece.json` on first read; they are video pieces. Their shot
  videos stay on disk and in `piece.json`, but are no longer shown. Episodes
  from before Fountain (a `script.json` and scene folders) are converted on
  their first read: each shot keeps its words and frame; its type and camera
  move become words in its action; its scene's characters and objects become its
  tags. The `script.json` stays on disk.

## Generating

`POST /assets` creates an asset (no images) and `PATCH /assets` renames it,
changes its description or picks its preferred variation. `POST
/assets/variations` (any asset; a location's first is its panorama), `POST /assets/regenerate` and
`POST /worlds/{world}/pieces/{piece}/shots/{shot}/generate`
wait for the render and return the result. A render that is already running
(the same variation, the same shot's frame or the same clip) is refused with 409, so a
second click never pays twice. `GET /worlds/{world}/renders` lists what is rendering in a world now (frames, clips, checks and asset variations), each with how long it has run; nothing is queued. Each image is rendered by one
`provider` (`gpt-image-sunburst`, `gpt-image-flare`, `nano-banana`, `flux-3` or `flux-3-klein`).

- **style**: always the world's style; generation is refused while it is
  empty. New worlds can start from a preset (`STYLES` in `prompt_manager.py`).
  The `ligne_claire_lineart` preset, kept word for word, also swaps in line-only
  framing for locations and final frames.
- **assets**: objects landscape (16:9), characters and locations 3:1 (21:9 with Nano Banana and FLUX 3 Image), always high quality. Several renders (regenerate all) run one after another; if one fails, the
  ones already made are kept and the failure comes back as a `warning`.
- **final frames**: the shot endpoint, with `{"provider": "nano-banana"}` (any of the models)
  (the piece's last one when left out), renders the shot's frame at 1K (1360×768 landscape) in the
  piece's aspect ratio (landscape, square, portrait or panorama: the same `ASPECT_RATIOS` locations use),
  with the GPT models at medium quality: in a still piece the finished picture, in a video piece a key
  frame for its clip. It is sent the image of every character and object tagged on the shot and every
  location tagged on its scene (as designs to reproduce, which with the world's style decide the look),
  plus their descriptions and the shot's text (the scene's heading and the shot's action; not its
  dialogue). Regenerating points `final` at the new image.
- **clips**: `POST /worlds/{world}/pieces/{piece}/clips/{clip}/video` renders a whole clip, a multi-shot
  video that cuts between its shots as its text goes, with Runware's MAGI-2 (`sandai:magi@2`) at 1080p,
  the clip's length (4 to 30 s, 10 by default, `PATCH .../clips/{clip}`), sent the width and height it
  lists for the piece's aspect ratio (1920×1080 landscape, 1440×1440 square, 1080×1920 portrait, 2206×946
  panorama). It is sent at most 10 reference images: the image (preferred, or the tagged variation) of
  every character and object tagged on its shots and of every location tagged on its scenes, then its
  shots' current key frames (`keyframe: false` with `PATCH .../shots/{shot}` leaves one out). The prompt
  names each image in order (a location as a panorama to frame on), then the clip's text without dialogue,
  the world's style, and a direction to keep the designs, to match the key frames, to move the camera
  only as the text says (still when it says nothing), and to have no dialogue or voices. It is refused
  without a current check (409) or with more than 10 references (422). The task runs async and is polled
  until done. The clip is saved as `{uuid8}-{clip id}-clip.mp4` in `clips/`, and its billed cost is logged
  (the list price, $0.08/s, marked estimated, if Runware reports none). The old video stays on disk.
