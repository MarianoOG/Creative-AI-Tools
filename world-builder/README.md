# World Builder

Build **worlds** with one visual style (characters, locations, objects), then write **pieces** in
[Fountain](https://fountain.io) and make them. Each action paragraph of a script is a shot.

- A **video** piece is cut into clips by its sections (`# Title`). Each clip is one multi-shot video of up to 30 seconds,
  made from the images of what is tagged in it and optional key frames.
- A **still** piece (an illustrated book, slides) is one picture per shot.

Images come from GPT-Image-2.6, Nano Banana 2.1 or 3, or FLUX 3, and clips from MAGI-2, all through Runware. Before a render, a
**Check** tags the shots, says what the text leaves out (TypeSafe's Jev), and lists missing assets and what to make
elsewhere, such as music or on-screen text (Gemini).

## The pages

| Page | What you do there |
| --- | --- |
| World | Create assets and pieces, see what the world has spent |
| Asset | Check that a character's text says all its sheet needs (such as its height, for the ruler), generate an asset's variations from its description and your reference images, and pick the preferred one |
| Script | Write the screenplay, preview it, see its problems, restore an older version |
| Storyboard | Tag shots, generate frames, export them. In a still piece, check each scene |
| Video | Set each clip's length and references, check it, generate it, export the clips |

![World](screenshots/page-world.png)
![Asset](screenshots/page-asset.png)
![Script](screenshots/page-script.png)
![Storyboard](screenshots/page-storyboard.png)
![Video](screenshots/page-video.png)

The pictures in these screenshots are placeholders, not renders, except the character sheet on the Asset page.

An AI assistant can do the same work in a conversation: see [MCP.md](MCP.md), which also covers Google Cloud Run.

## Run it

From `world-builder/`:

```bash
cp backend/.env.example backend/.env   # then fill in the three keys
docker compose up --build              # http://localhost:8501
```

Or without Docker, with Python 3.12:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r frontend/requirements.txt
(cd backend && uvicorn app.main:app --reload) &
(cd frontend && streamlit run app.py)
```

Tests: `cd backend && pip install pytest && python -m pytest`

## The code

`frontend/` (Streamlit) → `POST /api/<action>` → `backend/` (FastAPI) → `data/`. MCP tools and the app inside the chat
call the same actions.

| Backend file | What is in it |
| --- | --- |
| `main.py` | The HTTP server: actions, files, the API key |
| `actions.py` | Every action the frontend can call |
| `tools.py`, `app.html` | The MCP tools, and the app they show |
| `worlds.py`, `pieces.py` | Worlds and their assets; pieces, their scripts, shots and clips |
| `renders.py` | Render jobs, in the background |
| `checks.py`, `runware.py` | Calls to the models |
| `prompts.py` | Every prompt |
| `fountain.py` | Reading scripts, and carrying ids from one version to the next |
| `files.py`, `media.py` | Reading and writing files; thumbnails, contact sheets and links |

In the frontend, `api.py` calls the backend, `ui.py` holds what pages share, and `pages/` has one file per page.

## The data

There is no database. Everything is in `data/assets/` at the repository root (`DATA_DIR` replaces `data/`):

```text
<world>/
├── world.json                 style, context, and every asset with its variations
├── references/                uploaded images
├── characters/ locations/ objects/
└── pieces/<piece>/
    ├── script.fountain        the words, with ids and tags in hidden notes: [[wb: id=a3f9c2; chars=mara:older]]
    ├── piece.json             type, format, and each shot's and clip's file, length and check
    ├── shots/ clips/
    └── .versions/             the script before each save
```

- Nothing is overwritten or erased. A new render is a new file, and a deleted world or piece moves to a hidden `.deleted/`.
- A frame or clip keeps a fingerprint of what it was made from. When that changes, it is marked out of date.
- An edited shot keeps its id, and so its frame, unless it is rewritten beyond recognition.
- `mara` is an asset's preferred image, `mara:older` one variation.
- A script edited in another app needs **Reprocess file** on the Script page, which gives ids to what was added.
- Worlds from before `world.json`, and pieces from before `script.fountain` or in an `episodes/` folder, are not read. Open
  them once with commit `d7af8eb`, which converts them.
