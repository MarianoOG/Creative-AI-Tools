# World Builder

Build **worlds** with image models reached through one provider, Runware: OpenAI GPT-Image-2.6 (Sunburst or Flare), Nano Banana 2.1, FLUX 3 Image or FLUX 3 Image Klein (the cheapest and fastest). Each world has a `world.json` holding
its visual style, its **context** (free notes on the premise, cast and tone, never sent to a render) and its **characters**, **locations** and **objects** (with
their variations), and its **pieces**: screenplays written in plain
[Fountain](https://fountain.io), where each action paragraph is a shot. A
**video** piece is cut into clips by its sections (`# Title`), each one
multi-shot video of up to 30 seconds made from its reference images (the
characters, locations and objects tagged in it, and optional key frames); a
**still** piece (an illustrated book, slides) is one picture per shot.

| Service | What it does | `data/` access |
| --- | --- | --- |
| `backend/` (FastAPI) | All the logic: API calls, generation, files | read and write |
| `frontend/` (Streamlit) | The UI, calling the backend over HTTP | read-only |

Both services share the `data/` folder at the repository root (set `DATA_DIR`
to use another); worlds live in `data/assets/`. The backend returns paths relative to it, and the frontend
opens them itself. API docs are at http://localhost:8000/docs; how generation
works is in `backend/app/assets/README.md`.

The backend is also an MCP server, so an AI assistant can do the whole job in a conversation: see [MCP.md](MCP.md) to
run it locally or deploy it to Google Cloud Run.

## Pages

| Page | What it shows |
| --- | --- |
| World | The world's characters, locations and objects (each shown by its preferred image) and pieces (newest first, each with its type), one view each, picked in the top bar. Create assets (a name and a description) and pieces (a title, a synopsis, Video or Still, and an aspect ratio) from the New button in the bar; a new one opens on its own page. Click an image or Edit to open the asset. The bar also says what the world has spent on renders. |
| Asset | One asset, picked in the sidebar: edit its name and description, and generate, prefer, regenerate (one or all) and delete its variations (a character is one wide 3:1 sheet: front, three-quarter and back views, then a close-up of the face on the right; a location starts with one wide 3:1 panorama of the whole place, and its variations stay panoramas). |
| Script | The piece as a Fountain screenplay, in two views picked in the top bar: **Write** (a plain-text editor, with a **Cheat sheet** of Fountain to copy beside it and, for a video piece, its clips as saved: shots, length and how long its lines take to say) and **Preview** (the screenplay as it reads, unsaved edits included). Plain Fountain, no rules of the app's own: write freely. Each action paragraph is a shot and the dialogue under it belongs to it; in a video piece each section (`# Title`) is a clip (with none, the whole piece is one). The bar says what saving would change (+1 scene · −2 shots · 1 shot modified), opens the script's problems (syntax by line, and anyone who speaks without being a character of the world; tags are fixed on the Storyboard) and has **Save** and **Discard**. **Save** asks first, listing the changes (removals, and the frames they unlink, first); it calls no model, and keeps each shot's frame and each clip's video through edits (flagged as out of date when what they were made from changed). The ids and tags live in hidden notes in `script.fountain`, so they cannot be deleted from the editor. Every save keeps the previous script: **Versions** in the sidebar shows and restores them. Removing a shot is confirmed before the save, with no lasting notice after it. **Reprocess file** gives ids to what a file edited in another app added. The sidebar also has the piece, its aspect ratio and its type. Nothing is generated here. |
| Storyboard | The piece's frames, scene by scene, two per row: each scene's location, each shot's frame, words, characters and objects (pick them by hand, or let a Check add them), a warning when the shot changed after its frame, and a Generate or Regenerate button with its price (this world's average logged cost for the chosen model, else a rough list price). In a **still piece** each frame is the finished picture, and each scene has a **Check**: Jev tags it and says what each shot's text leaves out (framing, camera angle, who is seen, emotion), and Gemini lists the assets the world lacks and what to make elsewhere. In a **video piece** a frame is an optional key frame, sent with its clip unless unticked. The sidebar has the piece, the model (GPT-Image-2.6, Nano Banana 2.1 or FLUX 3, kept per piece) and **Export all frames** (a zip). The top bar generates every missing frame in one click, with its progress right under it; regenerating is one frame at a time, its progress under its button. Tags that name an asset the world does not have are listed at the top, each with **Remove** (and **Remove all**). |
| Video | A video piece's clips, one card each: its text, its length (4 to 30 s, paid per second), its video (flagged when its text, length or references changed after it), its **references** (the images sent, in order, at most 10: the tagged characters, locations and objects with an image, then its key frames, each of which can be left out), then **Check** and **Generate**. Check runs Jev and Gemini at once, in a few seconds: Jev adds the tags it finds (never removing one) and says which of who or what is seen, what happens, framing and camera the text does not say yet; Gemini lists the missing assets and what to build elsewhere (voice-over and dialogue, on-screen text, motion graphics, footage, music, sound effects). Generate, with its price, is enabled once the clip has a check of its current text: MAGI-2 at 1080p ($0.08/s list price) renders the clip as one multi-shot video from its references and text, in the world's style, with no voices. Check's and Generate's progress shows right under their buttons; a clip already rendering (from another tab) says so in place of Generate. Each card ends with the clip's next steps. The sidebar has **Export clips**: a zip of every clip's video, named in order, with `clips.csv` (each clip's start, length, file and text) and `assets.csv` (what the checks said to build elsewhere, and the missing assets). |

The sidebar holds the world picker, with **New world** above it (a name and the style preset it starts from) and a gear (the current world's name, style and context behind one Save, and its delete), and, on the piece pages, the piece, newest first. Every page starts with a top bar instead of a title: its views and main actions, staying on screen as the page scrolls. Under it, the World, Storyboard and Video pages show **Rendering now**: what is rendering in the world (or the piece) and for how long, updated every few seconds, with an X to hide it until something new starts; the page reloads when one finishes. There is no queue: every render starts as soon as it is asked for.
Nothing in the app removes a file. Deleting an asset or a variation only drops
it from `world.json` and its tags from the scripts (a deleted variation's tags fall back
to the asset's preferred image; its delete says where it is used); removing a shot from the script leaves its frame
on disk (restore an older version to link it again), and a new render leaves the old file on disk; deleting a world or a
piece moves its folder into a hidden `.deleted/` folder next to it. Each asks first.

Episodes from earlier versions become video pieces on first open (the
`episodes/` folder is renamed `pieces/`), keeping every frame; their per-shot
videos stay on disk but are no longer shown. Episodes made before the Fountain
script (a `script.json`) are converted too.

## Setup

From `world-builder/`:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r frontend/requirements.txt
cp backend/.env.example backend/.env   # then fill in RUNWARE_API_KEY, JEV_API_KEY and GEMINI_API_KEY
```

## Run locally

```bash
cd backend && uvicorn app.main:app --reload   # terminal 1
cd frontend && streamlit run app.py           # terminal 2
```

## Tests

```bash
cd backend && pip install pytest && python -m pytest tests
```

## Run with Docker

```bash
docker compose up --build
```

The UI is at http://localhost:8501. Both ports are bound to localhost only,
because neither service has authentication and both can spend API credits.
