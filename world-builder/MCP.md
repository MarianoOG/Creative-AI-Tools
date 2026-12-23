# World Builder in Claude (MCP)

The backend is also an MCP server: Claude builds the world, writes the script, checks it, generates and looks at the
result, in a conversation. An MCP app shows worlds and pieces inside the chat, with buttons to check, generate and
play. It uses the same functions, files and API keys as the Streamlit UI, so both show the same worlds.

## Tools

| Step | Tools | The check in that step |
| --- | --- | --- |
| World | `view_world`*, `save_world` | `next_steps` says what is missing |
| Characters, locations, objects | `save_assets`, `generate`*, `look` | Claude sees each image and corrects the description |
| Script | `save_script`, `view_piece`* | Syntax problems, and a question before removing a shot that has a frame |
| Before paying | `check_piece`, `edit_piece` | What the text leaves out, missing assets, what to build in the edit |
| Frames and clips | `generate`*, `wait_for_renders`, `look` | A clip needs a current check; Claude sees 12 frames of it in one image |
| Clean up | `remove` | Only what you ask for |

\* Shows the app. `generate` starts nothing when its estimate is over the `budget_usd` you agreed to; a button in the
app shows its price and spends it when clicked. Renders run in the background, up to eight at once.

Only in the Streamlit UI: uploading reference images, and the zip exports. In the conversation, each clip has its own
link or file path.

## Install locally

Follow Setup in the [README](README.md) first.

**Claude Desktop** starts the server itself. In Settings > Developer > Edit Config, add this with your own path, then
restart Claude Desktop:

```json
{
  "mcpServers": {
    "world-builder": {
      "command": "/path/to/Creative-AI-Tools/world-builder/.venv/bin/python",
      "args": ["-m", "app.connector"],
      "env": { "PYTHONPATH": "/path/to/Creative-AI-Tools/world-builder/backend" }
    }
  }
}
```

**Claude Code** connects to the running backend (`uvicorn` or Docker). It reads the text; a terminal does not draw the app:

```bash
claude mcp add --transport http world-builder http://localhost:8000/mcp
```

Claude Desktop's server is a process of its own: do not change the same world at the same time from it and from
the Streamlit UI, as each only knows about its own saves and renders in progress.

## Deploy to Google Cloud Run

One service (the backend image as it is) and one bucket, mounted as `/data`. Every request needs your key. From
`world-builder/`, with `gcloud` signed in and a project that has billing:

```bash
export PROJECT=your-project REGION=europe-west1 BUCKET=your-project-world-builder
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com

# The worlds. Hierarchical namespace is needed: the app renames folders.
gcloud storage buckets create gs://$BUCKET --location=$REGION \
  --uniform-bucket-level-access --enable-hierarchical-namespace --public-access-prevention

# An account that can only use this bucket and these secrets.
gcloud iam service-accounts create world-builder
export ACCOUNT=world-builder@$PROJECT.iam.gserviceaccount.com
gcloud storage buckets add-iam-policy-binding gs://$BUCKET \
  --member=serviceAccount:$ACCOUNT --role=roles/storage.objectUser

# The keys. MCP_API_KEY is a new one, that you will give to Claude: save it.
export MCP_API_KEY=$(openssl rand -hex 32); echo "$MCP_API_KEY"
for NAME in MCP_API_KEY RUNWARE_API_KEY JEV_API_KEY GEMINI_API_KEY; do
  if [ $NAME = MCP_API_KEY ]; then VALUE=$MCP_API_KEY; else printf "$NAME: "; read -rs VALUE; echo; fi
  printf %s "$VALUE" | gcloud secrets create $NAME --data-file=-
  gcloud secrets add-iam-policy-binding $NAME \
    --member=serviceAccount:$ACCOUNT --role=roles/secretmanager.secretAccessor
done

# The service.
export PUBLIC_URL=https://world-builder-$(gcloud projects describe $PROJECT --format='value(projectNumber)').$REGION.run.app
gcloud run deploy world-builder --source backend --region $REGION --port 8000 --service-account $ACCOUNT \
  --allow-unauthenticated --max-instances 1 --no-cpu-throttling --memory 2Gi --timeout 300 \
  --execution-environment gen2 \
  --add-volume name=data,type=cloud-storage,bucket=$BUCKET --add-volume-mount volume=data,mount-path=/data \
  --set-env-vars PUBLIC_URL=$PUBLIC_URL \
  --set-secrets MCP_API_KEY=MCP_API_KEY:latest,RUNWARE_API_KEY=RUNWARE_API_KEY:latest,JEV_API_KEY=JEV_API_KEY:latest,GEMINI_API_KEY=GEMINI_API_KEY:latest
```

Run the last command again to deploy a new version, when nothing is rendering. Check it:

```bash
curl -s -o /dev/null -w '%{http_code}\n' $PUBLIC_URL/worlds                             # 401
curl -s -H "x-api-key: $MCP_API_KEY" $PUBLIC_URL/worlds                                 # your worlds
```

Why these options:

- `--allow-unauthenticated`: Claude calls from Anthropic's servers and cannot sign in to Google. The backend asks for
  the key itself, and does not start on Cloud Run without one.
- `--max-instances 1`: the store is files and the locks are in memory, so there can only be one backend.
- `--no-cpu-throttling`: renders go on after the tool call that started them has answered.

With no requests, Cloud Run can stop the instance, and a render in progress is lost although it was paid for.
`wait_for_renders` and an open app keep it busy. To render and walk away, keep one instance up, which is
billed all the time: `gcloud run services update world-builder --region $REGION --min 1` (and `--min 0` after).

### Add it to Claude

In Claude, Customize > Connectors > Add > Add custom connector: the URL is `$PUBLIC_URL/mcp`, and the sign-in is **API
key** with header `x-api-key` (or **No sign-in**, and `x-api-key` under Request headers). It then works on the web,
desktop and mobile.

### Move worlds between your computer and the cloud

```bash
gcloud storage rsync -r ../data/assets gs://$BUCKET/assets     # up
gcloud storage rsync -r gs://$BUCKET/assets ../data/assets     # down, for example to use the Streamlit UI
```

Each copies one side over the other and does not merge: work on a world in one place at a time.

## How it is built

`backend/app/connector/`:

- `server.py`: the tools, over the HTTP API's own functions.
- `jobs.py`: renders in the background, because Claude's tool calls end after 240 seconds.
- `media.py`: images small enough for a tool result, contact sheets, and files by link or in pieces.
- `access.py`: the key, and the signed links (one file, for up to a day) that images and videos use.
- `app.html`: the MCP app, with `ext-apps.js` (the official MCP Apps client, vendored) put inside it when served.
