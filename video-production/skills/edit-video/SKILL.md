---
name: edit-video
description: "Edits a video as one landscape long-form video (mainly YouTube) or as vertical short-form videos (mainly YouTube Shorts), as many shorts as needed. Each video is its own Shotcut project that first says whether it is landscape or vertical, because each has its own rules. Renders it with what's already installed, checks the result and puts the finals in a Publish folder. Starts with a rough cut when the source is raw talking-head or course footage. Use when the user asks to edit, cut, reframe, subtitle, export or make a long or short video from footage, clips, an HTML animation or an existing video. It makes the videos only, not the post texts (captions)."
---

# Edit video

Turn source material into finished videos, with a Shotcut project behind every one so the user can open it and keep adjusting it. This skill makes the videos only; post texts (captions) are out of scope.

Read the file each step names, in this skill's folder:

| File | For |
|---|---|
| `rough-cut.md` | Raw talking-head or course footage: transcribe, cut, order by story, first draft `.mlt` |
| `formats.md` | Long-form and short-form specs, subtitles, safe areas, export settings |
| `sources.md` | HTML/canvas animations, several versions with the same audio, AI clips shorter than their slot |
| `sound-design.md` | Shots of one scene that each bring their own ambience: layer room tone, foley and effects so they sound like one place |
| `mlt-gotchas.md` | Verified Shotcut/MLT details. Read before writing or editing any `.mlt` |

## Ground rules

- **Install nothing.** Use what's already installed: `ffmpeg`/`ffprobe`, Shotcut's `melt` renderer (it renders projects), Node 22, Python 3 and a headless Chrome. If a step really needs something new (a transcription model, for example), stop and ask first. Never use an unofficial mirror without asking.
- **Shotcut 26.06 or newer is assumed.** If a step needs something newer, tell the user so they can upgrade.
- **Never modify or delete the originals.** Move them into the source folder unchanged.
- **Every deliverable has a Shotcut project** (`.mlt`) that renders exactly what was published. Render with melt from that project, never with a separate ffmpeg pipeline the project doesn't reflect.
- **Never overwrite the user's edits.** A new version is a new file (`<project>-long-v2.mlt`). If the Shotcut window has an older copy of a project open, say so: saving it would overwrite the new one.
- **Don't invent facts** in on-screen text, titles or inserts. Ask, or leave an INSERT placeholder that says what goes there and why.
- **Never publish or upload** anything. Posting is the user's job.

## Deliverables

A source gives one long-form video and as many short-form videos as needed. Each video is its own Shotcut project, and the project **starts by saying which kind it is**: landscape (long-form) or vertical (short-form). Each kind has its own rules, in `formats.md`.

By default a request produces **one** video: just define which one. The user can ask for more, or direct a different way of editing it.

Frame, subtitles and the rest of each kind's specs are in `formats.md`. Files are named `<project>-long-16x9.mp4` and `<project>-short-<name>-9x16.mp4`.

One short-form file serves every vertical platform. Don't make per-platform variants unless the user asks.

**Where the short comes from:** if the source is already short and vertical-friendly, reframe it. If it's long, propose 2–3 candidate moments (start–end, the hook line, why it stands alone) and let the user pick before building it. A short must make sense without the long video.

## Folder layout

Inside the project folder (e.g. `~/Videos/<Project>/`). If the project already has its own layout, keep it and tell the user how it maps to this one.

- `01 Source/`: originals, unchanged.
- `02 Edit/`: one `.mlt` per deliverable and version, the `.srt` files and `Transcripts/` (.txt and .srt per clip). Variants (motion graphics, comparisons) get a subfolder each.
- `03 Publish/`: **only the final video files.** No `.mlt`, `.srt`, notes or post texts.
- `_claude_scratch/`: anything temporary, deletable at the end.

Shotcut projects use absolute paths. After moving anything, rewrite the paths in every `.mlt` and re-render a few seconds of each project to prove it still finds its files. Never leave renders or projects in a temporary folder: Shotcut may not be able to open them there.

## Workflow

1. **Look before cutting.** `ffprobe` every source (size, fps, duration, audio, creation time). Make contact sheets (`ffmpeg ... -vf "fps=1/2,scale=320:-2,tile=7x4"`) and actually look at them: where the cuts are, where the subject sits in each shot, what text is already on screen.
2. **Raw footage? Rough cut first.** For talking-head or course footage, follow `rough-cut.md` and get the user's yes on the draft before going on. For an existing edit, an animation or a few finished clips, skip this step.
3. **Get the transcript.** Reuse what exists: the rough cut's transcripts, an `.srt`/`.vtt`, subtitle data in an HTML file, burned-in text or a script. If none exists, ask before transcribing.
4. **Pick the kind and build the project** per `formats.md`: landscape (long-form) or vertical (short-form). Use separate tracks so each layer can change on its own:
   - `V1`: footage
   - `V2`: subtitles, only when burned in
   - `V3`: optional titles, chapter cards and labels
   - `A1`: narration or music

   When shots of one scene each bring their own ambience, build the audio layers per `sound-design.md`.

   For a long-form video, export the `.srt` from the final cut, not from the raw transcript.
5. **A short-form project:** reframe per shot toward the subject, picked from the contact sheet rather than centred by default, and burn in the subtitles.
6. **Place on-screen text per shot, not globally.** For each shot, find the faces, hands, main object and motion, and put text in the empty part inside the safe area. Text over the main action is a bug.
7. **Render with melt** from each project into `03 Publish/`.
8. **Verify each render.** Check the duration against the audio and make a contact sheet with one frame per subtitle at its midpoint. Confirm there's sound (`volumedetect`), the picture isn't black (`signalstats`) and the loudness is near −14 LUFS. Fix and re-render until it passes. Only then report.
9. **Deliver.** Tell the user where each final, project and `.srt` is, plus the open questions (at most 2).
