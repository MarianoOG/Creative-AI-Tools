# World Builder as an MCP server

The backend is also an MCP server: in any AI app that connects to one, the assistant builds the world, writes the
script, checks it, generates and looks at the result, in a conversation. An
[MCP app](https://modelcontextprotocol.io/extensions/apps/overview) shows worlds and pieces inside the chat, with buttons
to check, generate and play, in the AI apps that draw them; the rest get text. It uses the same functions, files and API
keys as the Streamlit UI, so both show the same worlds.

## Tools

| Step | Tools | The check in that step |
| --- | --- | --- |
| World | `view_world`*, `save_world` | `next_steps` says what is missing |
| Characters, locations, objects | `save_assets`, `check_character`, `generate`, `show_asset`†, `look` | What a character's text leaves out; the assistant sees each image and corrects the description |
| Script | `save_script`, `view_piece`* | Syntax problems, and a question before removing a shot that has a frame |
| Before paying | `check_piece`, `edit_piece` | What the text leaves out, missing assets, what to build in the edit |
| Frames and clips | `generate`, `wait_for_renders`, `look` | A clip needs a current check; the assistant sees 12 frames of it in one image |
| Clean up | `remove` | Only what you ask for |

\* Shows the app. † Shows a card. `generate` starts nothing when its estimate is over the `budget_usd` you agreed to; a button in the
app shows its price and spends it when clicked. Renders run in the background, up to eight at once.

Only in the Streamlit UI: the zip exports. In the conversation, each clip has its own
link or file path.

## The cards

A card shows one item, picked with selectors, and has one action. It loads one image, so it opens fast in a world of any
size.

| Card | Ask for it with | What you can do in it |
| --- | --- | --- |
| Asset | "Show me Mara" | Pick an asset and a variation, and generate or regenerate its image with the model it was drawn with, with its price on the button |

Each card is a file in `backend/app/cards/`, drawn inside `shell.html`, which has the style and what cards share. The
text is in IBM Plex Sans where it is installed, else in the AI app's own font.

## The app

| Screen | What you can do in it |
| --- | --- |
| Worlds | Open a world |
| World | See its style, next steps, spending, pieces and its characters, locations or objects. Every variation of an asset has its own card: generate or regenerate its image, with its price on the button, and add up to four reference images (three if it is drawn from another variation), or remove one |
| Piece | Read the script, check each clip, generate key frames and clips, play a clip, and ask for a review of it in the chat |

References are inspiration for one variation: its next render uses them, and the assistant can look at them. They go in
with the button because an image attached to the chat cannot reach a tool.

## When a render fails

The app, the card and the Streamlit UI show the reason, with Runware's code and task id: look the id up in Runware's
dashboard, or send it to their support. The backend's log keeps it too: `docker compose logs backend | grep "Render failed"`.

- When Runware turns a render away because it is busy, it is sent again, up to three times.
- A render that may have started is never sent again on its own, because it could be paid for twice. If the connection
  drops, the backend asks for the result: up to 10 minutes for an image, 25 for a clip.

## Run it locally

Follow Setup in the [README](README.md) first, and start the backend (`uvicorn` or Docker).

**An app on this computer** (a terminal or an editor) connects to `http://localhost:8000/mcp`, over HTTP and with no
sign-in. Many read it from a file like this one:

```json
{ "mcpServers": { "world-builder": { "type": "http", "url": "http://localhost:8000/mcp" } } }
```

**An app on the web or a phone** connects from its maker's servers, so it needs a public address. While you try it, a
tunnel such as
[Cloudflare's](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/)
gives one:

```bash
cloudflared tunnel --url http://localhost:8000    # terminal 1: prints an https://... address
```

```bash
export PUBLIC_URL=https://the-address-it-printed MCP_API_KEY=$(openssl rand -hex 32)    # terminal 2, from backend/
echo "$MCP_API_KEY"; uvicorn app.main:app
```

Then [connect to it](#connect-with-the-key). To use the Streamlit UI at the same time, start it with the same
`MCP_API_KEY`.

## Connect with the key

Add a custom MCP server (some apps call it a connector) in your app's settings, with `$PUBLIC_URL/mcp` as its URL, and
your `MCP_API_KEY` as an API key in the `x-api-key` header. `Authorization: Bearer` works too. The app needs a field for
an API key or for request headers: one that only offers OAuth cannot connect.

The key is for one person: whoever has it can change every world and spend your API credits. To replace it, add a new
version of the `MCP_API_KEY` secret and run the deploy workflow again.

## Deploy to Google Cloud Run

One service (the backend image as it is) and one bucket, mounted as `/data`. Every request needs
[your key](#connect-with-the-key). You create the service once; after that, GitHub Actions builds the backend and
deploys it on every merge to `main` that changes `world-builder/backend/`.

### 1. Create the service

With `gcloud` signed in and a project that has billing:

```bash
export PROJECT=your-project REGION=europe-west1 BUCKET=your-project-world-builder
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com \
  storage.googleapis.com iamcredentials.googleapis.com sts.googleapis.com

# The worlds. Hierarchical namespace is needed: the app renames folders.
gcloud storage buckets create gs://$BUCKET --location=$REGION \
  --uniform-bucket-level-access --enable-hierarchical-namespace --public-access-prevention

# An account that can only use this bucket and these secrets.
gcloud iam service-accounts create world-builder
export ACCOUNT=world-builder@$PROJECT.iam.gserviceaccount.com
gcloud storage buckets add-iam-policy-binding gs://$BUCKET \
  --member=serviceAccount:$ACCOUNT --role=roles/storage.objectUser

# The keys. MCP_API_KEY is a new one, that you connect with: save it.
export MCP_API_KEY=$(openssl rand -hex 32); echo "$MCP_API_KEY"
for NAME in MCP_API_KEY RUNWARE_API_KEY JEV_API_KEY GEMINI_API_KEY; do
  if [ $NAME = MCP_API_KEY ]; then VALUE=$MCP_API_KEY; else printf "$NAME: "; read -rs VALUE; echo; fi
  printf %s "$VALUE" | gcloud secrets create $NAME --data-file=-
  gcloud secrets add-iam-policy-binding $NAME \
    --member=serviceAccount:$ACCOUNT --role=roles/secretmanager.secretAccessor
done

# The service, with a sample page in it until GitHub deploys the backend.
export PUBLIC_URL=https://world-builder-$(gcloud projects describe $PROJECT --format='value(projectNumber)').$REGION.run.app
gcloud run deploy world-builder --image us-docker.pkg.dev/cloudrun/container/hello --region $REGION --port 8000 \
  --service-account $ACCOUNT \
  --allow-unauthenticated --max-instances 1 --no-cpu-throttling --memory 2Gi --timeout 300 \
  --execution-environment gen2 \
  --add-volume name=data,type=cloud-storage,bucket=$BUCKET --add-volume-mount volume=data,mount-path=/data \
  --set-env-vars PUBLIC_URL=$PUBLIC_URL \
  --set-secrets MCP_API_KEY=MCP_API_KEY:latest,RUNWARE_API_KEY=RUNWARE_API_KEY:latest,JEV_API_KEY=JEV_API_KEY:latest,GEMINI_API_KEY=GEMINI_API_KEY:latest
```

### 2. Let GitHub deploy

In the same terminal. GitHub signs in with a short-lived token instead of a stored key, and only from the `main` branch
of your repository:

```bash
export REPO=your-user/your-repository
export NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
export DEPLOYER=world-builder-deploy@$PROJECT.iam.gserviceaccount.com

# Where the images go.
gcloud artifacts repositories create world-builder --repository-format=docker --location=$REGION

# An account that can only push those images and deploy this service.
gcloud iam service-accounts create world-builder-deploy
gcloud artifacts repositories add-iam-policy-binding world-builder --location=$REGION \
  --member=serviceAccount:$DEPLOYER --role=roles/artifactregistry.writer
gcloud run services add-iam-policy-binding world-builder --region=$REGION \
  --member=serviceAccount:$DEPLOYER --role=roles/run.developer
gcloud iam service-accounts add-iam-policy-binding $ACCOUNT \
  --member=serviceAccount:$DEPLOYER --role=roles/iam.serviceAccountUser

# GitHub may use that account.
gcloud iam workload-identity-pools create github --location=global
gcloud iam workload-identity-pools providers create-oidc github --location=global --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition="assertion.repository == '$REPO' && assertion.ref == 'refs/heads/main'"
gcloud iam service-accounts add-iam-policy-binding $DEPLOYER --role=roles/iam.workloadIdentityUser \
  --member=principalSet://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$REPO

# What the workflow reads. It does nothing until GCP_REGION is set.
gh secret set GCP_PROJECT --repo $REPO --body $PROJECT
gh secret set GCP_WORKLOAD_IDENTITY_PROVIDER --repo $REPO \
  --body projects/$NUMBER/locations/global/workloadIdentityPools/github/providers/github
gh variable set GCP_REGION --repo $REPO --body $REGION
```

Without `gh`, add the two secrets and the variable in the repository's Settings > Secrets and variables > Actions.

### 3. Deploy

The first time, run **World Builder backend** by hand in the repository's Actions tab (Run workflow). It builds the
image, runs the tests in it, and deploys it; if a test fails, the service stays as it was. A deploy can end a render in
progress: merge backend changes when nothing is rendering. Check it:

```bash
curl -X POST $PUBLIC_URL/api/list_worlds                                    # Missing or wrong API key
curl -X POST $PUBLIC_URL/api/list_worlds -H "x-api-key: $MCP_API_KEY"       # your worlds
```

Why the service has these options:

- `--allow-unauthenticated`: AI apps cannot sign in to Google. The backend asks for the key itself, and does not start on
  Cloud Run without one.
- `--max-instances 1`: the store is files and the locks are in memory, so there can only be one backend.
- `--no-cpu-throttling`: renders go on after the tool call that started them has answered.

With no requests, Cloud Run can stop the instance, and a render in progress is lost although it was paid for.
`wait_for_renders` and an open app keep it busy. To render and walk away, keep one instance up, which is
billed all the time: `gcloud run services update world-builder --region $REGION --min 1` (and `--min 0` after).

### Move worlds between your computer and the cloud

```bash
gcloud storage rsync -r data/assets gs://$BUCKET/assets     # up, from the repository's root
gcloud storage rsync -r gs://$BUCKET/assets data/assets     # down, for example to use the Streamlit UI
```

Each copies one side over the other and does not merge: work on a world in one place at a time.
