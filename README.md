# SentinelAI

Crisis intelligence platform MVP.

SentinelAI monitors crisis incidents, runs multi-agent investigation workflows, scores risk, and presents live intelligence in a full-stack dashboard. The app runs locally with seeded data, optional live news ingest, **semantic RAG chat**, and a **LangGraph** investigation pipeline.

## Stack

- **Frontend:** Next.js, TypeScript, Tailwind CSS, Recharts
- **Backend:** FastAPI, Pydantic, SQLAlchemy (SQLite by default; Postgres in production)
- **RAG:** pgvector in Postgres, FastEmbed (`BAAI/bge-small-en-v1.5`, 384-dim)
- **Agents:** LangGraph (research → verification → prediction → strategy → report, with verification sending research back when the reported death tolls differ)
- **Risk model:** logistic regression trained with scikit-learn; production loads only its weights
- **Optional:** a language model for chat answers and agent steps (open-weight `gpt-oss-120b` on Groq's free plan by default); GNews / NewsAPI for ingest
- **Planned:** Celery, Redis

## Project Structure

```txt
can-you-import-chat-from-chatgpt/
  backend/
    app/
      agents/          # LangGraph investigation workflow
      api/
      core/
      db/
      schemas/
      services/        # RAG, ingestion, incidents, analytics
  frontend/
    app/
    components/
    lib/
  docker-compose.yml   # backend, frontend, postgres+pgvector
```

## Run Locally

### VS Code

Open the repository root in VS Code. The shared workspace config in `.vscode/` adds recommended extensions, Python import paths, TypeScript SDK selection, debug launchers, and common tasks.

First-time setup:

```bash
# VS Code task: Backend: create venv
# VS Code task: Backend: install deps
# VS Code task: Frontend: install deps
```

Run the app from **Run and Debug** with **Full stack: FastAPI + Next.js**, or run the **Full stack: dev** task.

- Frontend: http://127.0.0.1:3000
- Backend: http://127.0.0.1:8000
- Health check task: **Backend: health check**

### Backend

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy .env.example .env          # optional: API keys
uvicorn app.main:app --reload --port 8000
```

Defaults:

- SQLite at `backend/sentinel.db` — chat uses **keyword** retrieval here, since SQLite has no pgvector
- Tables are created and seeded on first request

For semantic search, point at Postgres with the pgvector extension (production uses Neon):

```bash
DATABASE_URL=postgresql://user:password@host/dbname?sslmode=require
```

The `vector` extension, the `source_chunks` table and its HNSW index are created automatically.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000** (API: **http://127.0.0.1:8000**).

### Docker

```bash
docker compose up
```

Starts Postgres with pgvector, the backend and the frontend. The backend runs the same image `backend/Dockerfile` builds for deployment, so a local run and a deployed one share one dependency set and one embedding model.

The Dockerfile has four stages:

| Stage | Contents |
|---|---|
| `deps` | the dependency set, installed once into a virtualenv |
| `test` | `deps` + dev dependencies + the suite; **`pytest` runs during the build**, so a failing test fails the image |
| `build` | `deps` + the embedding model, baked in rather than downloaded on first use |
| `runtime` | the final image: no pip, no tests, no build context, and not root |

```bash
docker build --target test backend     # build the image only if the tests pass
docker build --target runtime backend  # what would be deployed
```

CI builds both stages on every push and checks that the runtime image serves `/health`.

**Production does not currently run this image.** The backend is deployed on Render's native Python runtime (`render.yaml`), because changing an existing free-tier service's runtime means standing up a new service on a new URL, and that migration wasn't worth the risk while the app was live. The image is what makes moving host — or outgrowing the free tier — a configuration change rather than a rewrite.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check |
| GET | `/api/incidents` | List incidents |
| GET | `/api/incidents/{id}` | Incident detail |
| POST | `/api/incidents/ingest` | Manual ingest |
| POST | `/api/incidents/ingest/mock` | Demo ingest |
| POST | `/api/incidents/ingest/real` | Public disaster and conflict feed ingest |
| POST | `/api/incidents/ingest/external` | GNews / NewsAPI |
| POST | `/api/chat` | RAG Q&A — reports whether `semantic` or `keyword` retrieval answered |
| POST | `/api/rag/reindex` | Sync the vector index (incremental; `?force=true` re-embeds all) |
| POST | `/api/ml/risk/predict` | Predict severity, confidence, and drivers |
| POST | `/api/agents/investigate/{id}` | LangGraph investigation |
| GET | `/api/agents/runs/{id}` | Agent run history |
| GET | `/api/reports/{id}` | List generated incident reports |
| POST | `/api/reports/{id}` | Generate executive Markdown report |
| GET | `/api/alerts` | Alerts raised, newest first, with delivery state |
| POST | `/api/alerts/{id}/acknowledge` | Mark an alert as seen |
| POST | `/api/monitor/follow-up` | Investigate and alert on active incidents (idempotent) |
| POST | `/api/monitor/tick` | Sync and follow up in the background if due; answers at once (for schedulers) |
| GET | `/api/analytics/overview` | Dashboard metrics |

## Ingestion

Real public feeds (no API key):

```bash
curl -X POST http://127.0.0.1:8000/api/incidents/ingest/real
```

This pulls recent earthquake data from the USGS GeoJSON feed, global disaster alerts from GDACS, current conflict-related coverage from GDELT with Google News RSS fallback, and crisis reports from ReliefWeb when reachable, then indexes the new sources for RAG chat. No API key is required; unavailable or throttled individual feeds do not block other public sources.

Manual:

```bash
curl -X POST http://127.0.0.1:8000/api/incidents/ingest \
  -H "Content-Type: application/json" \
  -d "{\"sources\":[{\"title\":\"Emergency flood warning\",\"url\":\"https://example.com/flood\",\"publisher\":\"Analyst Desk\",\"raw_text\":\"Emergency flood warning issued after heavy rainfall affected roads and hospitals.\",\"category\":\"Flood\",\"location\":\"India\"}]}"
```

Mock (no API keys):

```bash
curl -X POST http://127.0.0.1:8000/api/incidents/ingest/mock
```

External news (set `GNEWS_API_KEY` or `NEWS_API_KEY` in `backend/.env`):

```bash
curl -X POST http://127.0.0.1:8000/api/incidents/ingest/external \
  -H "Content-Type: application/json" \
  -d "{\"provider\":\"gnews\",\"query\":\"flood warning outbreak wildfire\",\"max_results\":5}"
```

### Entity resolution

One event is one incident. A report about something already tracked becomes another source of that incident instead of a new one (`backend/app/services/entity_resolution.py`):

- **Earthquakes** match on physical identity: epicentres within 100 km, magnitudes within 0.5, origin times within 5 minutes. This catches USGS and GDACS reporting the same quake while keeping real aftershocks apart.
- **News** matches a report in the same category from the last 48 hours on an identical headline, or on embedding similarity of at least 0.92. Text that is mostly not in Latin script needs an identical headline, because the embedding model is English-only.
- **Similarity is not enough when the toll falls.** A later report that gives fewer deaths than the earlier one never matches on similarity, because a toll still being counted only rises. Daily reports from one conflict read alike: two Gaza attacks a day apart ("3 Palestinians killed", then "kill Palestinian woman") scored 0.94.
- **The title follows the toll.** An incident takes the headline of its earliest report with the highest death toll, so a toll counted up from 33 to 50 shows 50.
- **GDACS cyclones and floods** are never matched on text, because their alerts come from templates and different storms read alike. Each has a unique event id in its URL.

The thresholds were set against the live data; the module docstring records the cases. Incidents ingested before this existed can be merged with `python scripts/merge_duplicates.py` (a dry run; add `--apply --backup FILE` to merge). Merged ids stay valid as aliases of the incident they joined.

A merge the rules now refuse can be undone. `python scripts/split_incident.py` lists the pairs, and `python scripts/split_incident.py INCIDENT SOURCE... --apply --backup FILE` moves those reports into an incident of their own. That incident takes back the id the reports had before the merge. `python scripts/tidy_incident_text.py` decodes HTML entities left in older feed text, and re-titles incidents by their toll. Re-index after either script.

### Geocoding

News feeds file stories under "Global". When a report has no coordinates, `backend/app/services/geocoder.py` reads the place from its headline. The rules favour precision, so an incident is left unlocated rather than put in the wrong place:

- The most specific place named wins: city, then region or sea, then country. A place after "in", "near" and similar words wins a tie.
- Demonyms ("Russian shelling") and the US, which is a party to most international stories, never count as the location on their own.
- Names that double as common words or first names (Nice, Victoria) are ignored.

The map draws region- and country-level positions as hollow rings, because they are approximate.

Place names come from [GeoNames](https://www.geonames.org/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The index covers countries, first-level regions, and cities that are capitals, regional seats or have 100,000+ people. `scripts/build_gazetteer.py` compiles it into `app/data/gazetteer.json.gz`. To locate incidents stored before geocoding existed, run `python scripts/geocode_incidents.py` (a dry run; add `--apply --backup FILE` to save).

### Evaluation

`backend/eval/` measures the system instead of eyeballing it.

**The labelled set:** 227 incidents, labelled on one scale borrowed from USGS PAGER (deaths of 0 / 1–99 / 100–999 / 1,000+ map to low / medium / high / critical; see `eval/RUBRIC.md`).
- Disasters take the agencies' own alerts.
- Historical yellow, orange and red USGS quakes and orange and red GDACS events supply the higher severities, since the live data has only green alerts.
- News is labelled by reported casualties, and each label was reviewed.

**The golden questions:** 28 chat questions, each listing the incidents a correct answer should cite.

```bash
python -m eval.build_dataset          # refresh the live part (needs DATABASE_URL)
python -m eval.run_eval --save NAME   # writes eval/results/NAME.md
```

Baseline (`eval/results/baseline.md`):
- The heuristic risk model rates almost everything medium, for **14% severity accuracy** (macro F1 0.06). It ignores the agencies' alerts entirely. The trained model that replaced it scores **98% cross-validated** (see Risk scoring).
- Retrieval recall@4 is **0.83 with pgvector semantic search, against 0.66 with the keyword search** that served every query while the old vector store was down.

### Tests

The tests cover entity resolution, geocoding, credibility, the risk model, the agents and the model gateway. They run against in-memory SQLite, without network access or a model download:

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

GitHub Actions (`.github/workflows/tests.yml`) runs them on every push and pull request, on Python 3.12.8 as Render does. The same workflow type-checks and builds the frontend as Vercel does.

## RAG (semantic chat)

- **pgvector** — embeddings live in Postgres beside the incidents, in a `source_chunks` table with an HNSW cosine index. One datastore, no separate vector service.
- **Live joins** — search joins back to incidents, so category, severity and risk are always current rather than copied in at index time
- **FastEmbed** — local embeddings, no API key. The model is downloaded at build time (`scripts/prefetch_model.py`) so cold starts load it from disk in well under a second
- **Incremental indexing** — each chunk stores a content hash; a reindex embeds only what changed
- **Fits the free server's 512 MB** — texts are embedded 2 at a time with ONNX Runtime's memory arena off. Embedding all 201 live chunks in one call adds about 33 MB, and the memory is released afterwards. In batches of 64, the same call added over 1 GB and the free server was killed. The vectors are identical either way.
- **Similarity floor** — chunks below `RAG_MIN_SIMILARITY` (0.60, calibrated on live queries) are not cited, so off-topic questions get "nothing found" instead of irrelevant sources
- **Keyword fallback** — used only when semantic search is unavailable (SQLite, empty index, query error); the response says which path answered
- **Written answers** — the configured language model writes the answer from the cited sources (see below); without one, a template does, and the response says which

Reindex:

```bash
curl -X POST http://127.0.0.1:8000/api/rag/reindex
```

Useful `.env` knobs:

```bash
RAG_CHUNK_CHARS=900
RAG_CHUNK_OVERLAP_CHARS=150
RAG_MIN_SIMILARITY=0.60
EMBEDDING_BATCH_SIZE=2
EMBEDDING_MEMORY_ARENA=false
USE_OPENAI_EMBEDDINGS=false
OPENAI_API_KEY=
```

## LangGraph agents

Click **Investigate** on an incident, or:

```bash
curl -X POST http://127.0.0.1:8000/api/agents/investigate/inc-001
```

Pipeline: **Research → Verification → Prediction → Strategy → Report**, with one decision:

```
Research ──► Verification ──► Prediction ──► Strategy ──► Report
   ▲              │
   └──────────────┘  once, when the reports give different death tolls
```

- **The decision.** Verification reads the death toll from every report, oldest first. Where the reports differ, it sends the investigation back to research once, to ask whether they describe one event whose toll changed or different events. A second verification checks that answer against the reports and records `same_event` and `current_toll`. The toll can only be a figure some report gave. On live data it settles the Myanmar airstrike (33 → 49 → 50, one event, 50). It also flags a Gaza pair as two attacks on consecutive days that had been merged as one incident.
- **Grounded.** Every step is told to use only its inputs and to say what is missing. Research attributes each claim to the outlet that reported it.
- **Playbook actions.** Strategy chooses and orders the playbook's actions (`backend/app/services/playbook.py`) and gives a reason for each. It cannot add actions of its own, and an investigation never changes the incident's recommended actions.
- **Context.** Uses the incident's own sources, plus semantically similar *other* incidents.
- **Authorship.** With a language model configured, each step is written by the model; otherwise by a template grounded in the incident's data. Each step says which.
- **History.** Keeps every investigation (the latest 20 per incident), each with the model calls and tokens it used.

### The language model, on a free plan

The agents and chat answers use **`openai/gpt-oss-120b`**, an open-weight model (Apache 2.0), served by **Groq's free plan**. The plan needs no credit card and allows 1,000 requests and 200,000 tokens a day. Set one variable:

```
LLM_API_KEY=<key from console.groq.com>
```

It can never cost money:
- **Budget.** The app counts its own tokens per day and stops at `LLM_DAILY_TOKEN_BUDGET` (150,000), below the free limit. After that, the agents use their templates until the next day.
- **Cache.** A prompt seen before is answered from storage, so re-running an unchanged investigation spends nothing.
- **Fallback.** Any failure, such as a rate limit, also falls back to the template instead of an error.

An investigation is five model calls, or seven when the reports disagree on the toll: about 3,000–5,000 tokens.

The gateway (`backend/app/agents/llm.py`) speaks the OpenAI-compatible API. Any other endpoint works by setting `LLM_BASE_URL` and `LLM_MODEL`, including a self-hosted open model on Ollama, llama.cpp or vLLM, with no code change.

## Acting on its own

Storing a sync's reports is quick. Investigating what it turned up and delivering alerts is not — the first is model calls, the second an HTTP round trip to someone else's endpoint — so they are a separate call, triggered after the sync rather than inside it:

```
POST /api/incidents/ingest/real   store the reports, return
POST /api/monitor/follow-up       investigate what warrants it, alert on it
```

A scheduler triggers both through `POST /api/monitor/tick` (see Scheduling below). The follow-up works from **derived state** rather than a queue: what needs investigating is "active, severe, no investigation on file", and what needs alerting is the same question asked of the alerts table. So it is idempotent, repeating it does nothing the first call already did, and a missed run costs nothing — the next one picks up whatever is outstanding.

It is also the seam a separate worker would take: the follow-up already has its own entry point and its own trigger, so moving it off the web process is a deployment change rather than a code change. It is not one today because free services share a single monthly instance-hour pool, and exceeding it suspends every service in the account — including the dashboard a worker would feed.

### Scheduling

GitHub's scheduled workflow was meant to sync every 30 minutes. In practice it ran every 6-12 hours (median 8.6 in late November 2026), because GitHub delays schedules on quiet repositories, and the dashboard spent most of each day reading "stalled".

An external scheduler keeps time, but cron-job.org's free plan gives up on a request after 30 seconds, and a sync takes about 35 plus up to a minute for the free server to wake. So `POST /api/monitor/tick` answers at once and runs the sync and follow-up after the response:

- **202** when it started a sync; **200** when one was not due (fewer than `SYNC_INTERVAL_MINUTES`, 30, since the last) or is already running.
- "Due" is read from the last recorded feed attempt in the database, so it survives restarts and every caller shares it.
- An in-process lock stops two syncs overlapping.

The external scheduler calls it every **10 minutes**: a sync runs every third call, and the calls in between keep the free server from sleeping, so it always answers inside the scheduler's timeout. One always-awake service uses about 744 of the free plan's 750 monthly instance hours. GitHub's workflow calls the same endpoint as a backup.

### Unprompted investigation

Incidents that are **active**, at or above `AUTO_INVESTIGATE_MIN_SEVERITY` (medium), and have **never** been investigated are investigated, worst risk score first, at most `AUTO_INVESTIGATE_MAX_PER_SYNC` (3) per run. The cap exists because each investigation spends model calls: at roughly 4,000 tokens, the daily budget is about 37 of them.

Already-investigated incidents are skipped, so re-reporting the same story does not re-run the agents. One failure is logged and the rest continue, and a failed investigation pass does not stop alerting.

### Alerts

An alert is raised when an **active** incident is at or above `ALERT_MIN_SEVERITY` (medium), **once per incident per severity band**. The band rather than the event is the unit: an incident escalating from medium to high alerts again, because that is new information, while the same incident being re-reported at the same severity does not. Medium is the floor because the severity bands come from death tolls — medium means a report of 1-99 deaths. Severity already passes the credibility gate, so an alert cannot be raised on a single unverified report.

Being active matters as much as the threshold, and that came from measuring rather than guessing. Of 967 stored incidents, 82 are medium or above but only 3 are still being reported: severity is never retired when reporting stops, so alerting on severity alone would have fired on months of history.

Delivery is a POST of the alert as JSON to `ALERT_WEBHOOK_URL` — a chat webhook, an automation, another service. The payload carries `text` and `content` for chat endpoints plus the structured alert and incident.

**Delivery is recorded on the alert, not required by it.** An alert that could not be sent is still raised, still shown, and carries its delivery error, because a silent delivery failure is what makes an alerting system worse than none. With no webhook configured, alerts are raised and displayed and nothing is sent.

The dashboard leads with unacknowledged alerts and each can be acknowledged, which writes through the same server-side proxy as the sync button so the admin key never reaches the browser.

```bash
ALERT_WEBHOOK_URL=https://example.com/hooks/sentinel
ALERT_MIN_SEVERITY=medium
AUTO_INVESTIGATE_MIN_SEVERITY=medium
AUTO_INVESTIGATE_MAX_PER_SYNC=3
```

## Risk scoring (trained)

The pipeline rates each report with `sentinel-logistic-risk-v3`, a multinomial logistic regression trained on the labelled evaluation set (`backend/eval/train_risk.py`). Its inputs are only what a report carries on arrival (`app/ml/features.py`): the agency's alert level, reported deaths and injuries, earthquake magnitude, the keyword signals the old heuristic used, and the category.

**Accuracy: 98% cross-validated (macro F1 0.98), against 14% for the hand-tuned v2 heuristic it replaces.** "Cross-validated" means each incident was rated by a model trained without it. The heuristic rated nearly everything medium. The two kinds of incident tell different stories:
- **Disasters, 100%.** The model learned to trust the agencies' alerts, which the heuristic ignored.
- **News, 91%.** This is the harder test. Its misses are reports whose impact the casualty reader cannot see: "deadly" with no figure, damage to ships, Russian-language headlines.

No training example reports 100 or more deaths, so for those the labelling rubric's own thresholds act as a floor (100+ is high, 1,000+ critical). The risk score is the severity band (25 points each) plus the model's confidence within it, so low is 6–25 and critical 81–100.

Production loads the learned weights from `app/ml/risk_model_v3.json` and does not need scikit-learn. To retrain: `pip install -r requirements-dev.txt && python -m eval.train_risk`.

Source credibility is deliberately not part of the score. It measures how sure we are of a report, not how bad the event is: in v1 a trusted source raised the risk of minor events. The `source_credibility` request field is still accepted, but it is ignored.

### Credibility and severity

Each source's credibility comes from its publisher, by type of organisation (`backend/app/services/credibility.py`):

| Publisher | Credibility |
|-----------|-------------|
| Official and scientific agencies (USGS, GDACS, UN) | 0.95 |
| Wire services (Reuters, AP, AFP) | 0.90 |
| Established newsrooms on a published list | 0.80 |
| Anything else | 0.55 |
| User-generated platforms (Facebook, X, Telegram, ...) | 0.30 |

More sources make an incident more credible, not more severe, but only when they are independent. The feeds carry headlines rather than article text, so independence is judged from headlines and publishers:

- **Reprints count once.** A source belongs to the outlet whose story it repeats, judged by headline overlap with numbers masked. On the live data every reprint overlapped 100% and every independent report 41% or less.
- **One newsroom counts once.** Several articles from the same outlet are one source.
- **Automated feeds count once.** GDACS builds quake alerts from the same seismic data as USGS.
- **Social posts count once**, however many there are.

The independent sources then combine as separate chances the report is true: `1 − (1 − c₁)(1 − c₂)…`. Two unrecognised sites agreeing count about as much as one recognised newsroom.

Severity is capped by that combined credibility: **critical** needs 90% and **high** needs 75%. A lone unverified report that the score would rate critical shows as medium, with the reason, and an independent corroborating report lifts the cap.

The incident page shows the combined credibility and the number of independent sources, and labels each reprint with the outlet it repeats. The verification agent reports the same analysis.

It returns:

- `risk_score`
- `severity`
- `confidence`
- `drivers`
- `feature_importance`

Try it directly:

```bash
curl -X POST http://127.0.0.1:8000/api/ml/risk/predict \
  -H "Content-Type: application/json" \
  -d "{\"title\":\"Hospital ransomware outage\",\"text\":\"Multiple hospitals reported emergency outages after a ransomware campaign affected lab and scheduling systems.\",\"category\":\"Cybersecurity\",\"source_credibility\":0.82,\"source_count\":3}"
```

## Frontend views

- `/` — dashboard, map, charts, RAG chat, active incidents, and investigation trigger
- `/incidents/[id]` — incident detail, sources, timeline, risk explanation, agent outputs, and report generation

## Configuration

Copy `backend/.env.example` to `backend/.env`:

- `OPENAI_API_KEY` — chat + agents
- `GNEWS_API_KEY` / `NEWS_API_KEY` — external ingest
- `DATABASE_URL` — Postgres with pgvector enables semantic search; SQLite falls back to keywords

## Backend capabilities

- SQLAlchemy models: incidents, sources, timeline, agent runs, reports
- Tables created and seeded on first request
- New incidents embedded automatically after each ingest
- Heuristic risk scoring with per-feature explanations
- LangGraph multi-agent investigations
- Manual, mock, GNews, and NewsAPI ingestion
- Incident-level executive report generation
