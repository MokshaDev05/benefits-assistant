# GCP Setup Guide — Agent Search (Phase 2)

This guide covers the manual Google Cloud steps required to enable the Agent Search retrieval backend. The application code and ingestion script are already implemented. What follows is the one-time infrastructure configuration you perform in the Cloud Console or with `gcloud`.

> **Not required for local development.** The application runs fully offline with `USE_AGENT_SEARCH=false` (the default). Complete this guide only when you want to test or demonstrate the Agent Search path.

---

## Prerequisites

- A Google Cloud project with billing enabled
- The `gcloud` CLI installed and authenticated (`gcloud auth login`)
- Owner or Editor role on the project, or the specific IAM roles listed below
- Python virtual environment activated with project dependencies installed

---

## Step 1 — Enable the Discovery Engine API

Agent Search is part of the Discovery Engine (Vertex AI Search) service family.

```bash
gcloud services enable discoveryengine.googleapis.com \
  --project=YOUR_PROJECT_ID
```

Verify the API is enabled:

```bash
gcloud services list --enabled --filter="name:discoveryengine" \
  --project=YOUR_PROJECT_ID
```

---

## Step 2 — Create an Unstructured Data Store

Open the Cloud Console and navigate to **Agent Builder** → **Data Stores** → **Create data store**.

1. Select **Cloud Storage** or **Website** as the source — choose **No import** for now (you will ingest from the script).
2. Select **Unstructured documents** as the content type.
3. Set the region. Use **Global** unless you have a data-residency requirement (the default `AGENT_SEARCH_LOCATION=global` matches this).
4. Name the data store (e.g. `benefits-policy-store`).
5. Click **Create**.

Note the **Data store ID** from the details page — you will need it in Step 4.

---

## Step 3 — Create a Search App (Engine)

After the data store is created, you must attach it to a search application.

1. In **Agent Builder**, go to **Apps** → **Create app**.
2. Select **Search** as the app type.
3. Select **Generic** (not Healthcare or Media).
4. Attach the data store you just created.
5. Name the app (e.g. `benefits-policy-app`).
6. Click **Create**.

Note the **App ID** (also called Engine ID) from the app details page. This is the value for `AGENT_SEARCH_ENGINE_ID`.

> **Important:** The Engine ID and the Data Store ID are separate values. The ingestion script writes to the data store; the application queries via the engine. In many setups the two IDs are different strings.

---

## Step 4 — Grant IAM Roles

### For local development with Application Default Credentials

Grant your personal Google account the viewer role so local runs can query Agent Search:

```bash
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="user:you@example.com" \
  --role="roles/discoveryengine.viewer"
```

### For the ingestion script

The account running the ingestion script needs write access:

```bash
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="user:you@example.com" \
  --role="roles/discoveryengine.editor"
```

`roles/discoveryengine.editor` includes both read and write permissions, so a single binding covers both ingestion and querying during development.

### For a deployed service account (when running on Cloud Run / GKE)

```bash
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:your-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/discoveryengine.viewer"
```

---

## Step 5 — Configure Application Default Credentials Locally

The application and the ingestion script both use the Google Cloud client libraries, which rely on Application Default Credentials (ADC) when no explicit credentials are provided.

```bash
gcloud auth application-default login
```

This opens a browser window. After completing the OAuth flow, credentials are written to `~/.config/gcloud/application_default_credentials.json` and are picked up automatically by the SDK.

Verify ADC is working:

```bash
gcloud auth application-default print-access-token
```

A token printed to stdout confirms ADC is configured correctly.

---

## Step 6 — Configure Environment Variables

Copy `.env.example` to `.env` if you have not already done so:

```bash
cp .env.example .env
```

Edit `.env` and set the four Agent Search variables:

```bash
USE_AGENT_SEARCH=true

AGENT_SEARCH_PROJECT=YOUR_PROJECT_ID
AGENT_SEARCH_ENGINE_ID=YOUR_ENGINE_ID
AGENT_SEARCH_LOCATION=global
```

| Variable | Where to find the value |
|---|---|
| `AGENT_SEARCH_PROJECT` | Cloud Console → project selector (the project ID, not the project name) |
| `AGENT_SEARCH_ENGINE_ID` | Agent Builder → Apps → your app → App ID |
| `AGENT_SEARCH_LOCATION` | `global` unless you chose a specific region in Step 2 |

> **Do not commit `.env` to version control.** It is listed in `.gitignore`.

---

## Step 7 — Ingest Policy Documents

The five HR policy Markdown files in `data/policies/` must be uploaded to the data store before the application can retrieve them.

### Dry run (no GCP calls — verify documents are found)

```bash
python scripts/ingest_policies.py --dry-run
```

Expected output lists all five documents with their extracted titles and citations. No credentials are required for this step.

### Real ingestion

```bash
AGENT_SEARCH_PROJECT=YOUR_PROJECT_ID \
AGENT_SEARCH_ENGINE_ID=YOUR_ENGINE_ID \
python scripts/ingest_policies.py
```

Or, if the variables are already set in `.env` and you source it:

```bash
set -o allexport && source .env && set +o allexport
python scripts/ingest_policies.py
```

The script uploads all five documents as a single batch import operation and waits up to 300 seconds for the long-running operation to complete. Documents are keyed by filename stem, so re-running the script updates existing documents rather than creating duplicates (INCREMENTAL reconciliation mode).

### Override the data store ID

If your engine ID and data store ID differ, pass the data store ID explicitly:

```bash
AGENT_SEARCH_PROJECT=YOUR_PROJECT_ID \
AGENT_SEARCH_ENGINE_ID=YOUR_ENGINE_ID \
python scripts/ingest_policies.py --data-store-id YOUR_DATA_STORE_ID
```

---

## Step 8 — Start the Application with Agent Search Enabled

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The startup log will include a line such as:

```
INFO  get_policy_retriever: using AgentSearchRetriever (engine=YOUR_ENGINE_ID location=global)
```

If the retriever fails to initialize (missing credentials, misconfigured variables), you will see:

```
WARNING  AgentSearchRetriever could not be initialised (...); falling back to LocalKeywordRetriever.
```

and the application continues with local retrieval. No restart is required after fixing credentials — `reset_retriever()` is only available in tests; in production, restart the process to pick up the new singleton.

---

## Step 9 — Verify a Live Policy Query

Check the health endpoint to confirm the active retrieval backend:

```bash
curl http://localhost:8000/api/v1/health
```

When Agent Search is active, `retrieval_provider` will be `agent-search/YOUR_ENGINE_ID`:

```json
{
  "status": "ok",
  "retrieval_provider": "agent-search/YOUR_ENGINE_ID",
  "retrieval_provider_status": "ok"
}
```

Send a policy question:

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Employee-ID: EMP-001" \
  -d '{"message": "How do I update my direct deposit?"}'
```

A successful Agent Search response will include citations referencing the ingested policy documents.

---

## Step 10 — Switch Back to Local Retrieval

Set `USE_AGENT_SEARCH=false` in `.env` (or leave it unset) and restart the application:

```bash
USE_AGENT_SEARCH=false uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The health endpoint will then report `retrieval_provider: local-keyword-retriever (Phase 1)`. No GCP credentials are required in this mode.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `WARNING: AgentSearchRetriever could not be initialised` | Missing `AGENT_SEARCH_PROJECT` or `AGENT_SEARCH_ENGINE_ID` | Set both variables and restart |
| `google.auth.exceptions.DefaultCredentialsError` | ADC not configured | Run `gcloud auth application-default login` |
| `google.api_core.exceptions.PermissionDenied` | IAM role missing | Grant `roles/discoveryengine.viewer` to your account (Step 4) |
| `google.api_core.exceptions.NotFound` | Wrong engine ID or data store not created | Verify the App ID in Agent Builder → Apps |
| Health reports `local-keyword-retriever` despite `USE_AGENT_SEARCH=true` | Initialization failed silently | Check application logs for the WARNING line above |
| Ingestion script exits with `ERROR: Missing required environment variable(s)` | Variables not exported | Pass them inline or `source .env` before running |
| Citations appear empty after ingestion | Data store indexing still in progress | Wait 5–15 minutes after ingestion before querying |

---

## Cost Notes

- Discovery Engine charges per query and per document indexed. See [Google Cloud pricing](https://cloud.google.com/generative-ai-app-builder/pricing) for current rates.
- Five small Markdown policy documents incur negligible storage cost.
- Queries from local development are billed against the project set in `AGENT_SEARCH_PROJECT`.
- All tests in this repository run offline and incur no GCP cost.
