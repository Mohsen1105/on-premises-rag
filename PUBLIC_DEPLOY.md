# Public deployment guide

Deploy a **privacy-safe** branch of the Drilling Report Assistant on your company website. Production drilling data never leaves your internal network; public visitors only see data they submit themselves.

Two modes are supported:

| Mode | Use case | Data lifetime |
|------|----------|---------------|
| **Ephemeral demo session** (recommended) | “Try it” widget on the marketing site | Minutes — auto-deleted |
| **Persistent submit** | Partner uploads sample reports you keep | Until you delete the `submitted` dataset |

---

## Architecture overview

```mermaid
flowchart TB
  subgraph website [Company website]
    IFRAME[iframe / embed]
    DEMO[/demo page]
  end

  subgraph api [Graph RAG API :8002]
    START[POST /session/start]
    INGEST[POST /session/id/ingest]
    PREVIEW[GET /session/id/preview]
    END[POST /session/id/end]
    QUERY[POST /query + X-Session-Id]
  end

  subgraph staging [Temp volume per user]
    JSON[staging/report_NNN.json]
    CSV[csv/reports.csv]
  end

  subgraph graph [Neo4j]
    NODES[(Nodes tagged dataset=session:abc123)]
  end

  IFRAME --> DEMO
  DEMO --> START
  START --> staging
  DEMO --> INGEST
  INGEST --> JSON
  INGEST --> CSV
  INGEST --> NODES
  INGEST --> PREVIEW
  DEMO --> END
  END -->|DETACH DELETE| NODES
  END -->|rmtree| staging
  DEMO --> QUERY
  QUERY --> NODES
```

---

## Per-user ephemeral session (recommended scenario)

Each website visitor follows this flow:

### 1. Split temp volume (minutes)

On **Start session**, the API:

- Generates a short session id (e.g. `a1b2c3d4e5f6`)
- Creates an isolated folder: `data/sessions/<session_id>/`
  - `staging/` — one JSON file per submitted report
  - `csv/reports.csv` — append-only CSV built as items arrive
  - `session.json` — session metadata and grid preview rows
- Tags all Neo4j nodes with `dataset: session:<session_id>`
- Sets expiry (default **30 minutes**, configurable)

```bash
SESSION_TTL_MINUTES=30
```

Expired sessions are cleaned automatically on the next `POST /session/start`.

### 2. Staging file per item

Each **Import** click:

1. Writes `staging/report_001.json` (full payload)
2. Appends one row to `csv/reports.csv`
3. Runs the ingest pipeline (MERGE well, report, mud, bit)
4. Generates an embedding for semantic search
5. Returns a **preview row** for the UI grid

You can also batch from the CLI into a session dataset (advanced):

```bash
# Persistent submit (not ephemeral)
python -m pipeline.ingest_user_data --file data/submissions/example_report.json
```

### 3. Data grid after each import

The demo page (`GET /demo`) calls:

```http
GET /session/{session_id}/preview
```

Response includes columns suitable for a table:

| # | Well | Date | Summary | From | To | Mud | Bit | Status |
|---|------|------|---------|------|-----|-----|-----|--------|

The grid updates after every successful `POST /session/{session_id}/ingest`.

### 4. Graphical data flow

The demo page renders a **Mermaid flowchart** (updated live via status text):

```mermaid
flowchart LR
  A[Web form] --> B[JSON staging file]
  B --> C[CSV append]
  C --> D[Ingest pipeline]
  D --> E[Neo4j graph]
  E --> F[Embedding]
  F --> G[Preview grid]
  G --> H[End session / cleanup]
```

Embed on your site:

```html
<iframe
  src="https://rag-api.your-company.com/demo"
  width="100%"
  height="1100"
  style="border:none;"
  title="Drilling RAG live demo"
></iframe>
```

### 5. Cleanup and user notification

When the user clicks **End session** (or TTL expires):

1. `MATCH (n) WHERE n.dataset = 'session:<id>' DETACH DELETE n`
2. `shutil.rmtree(data/sessions/<id>)`
3. API returns a human-readable message shown in the UI:

> Your demo session has ended. Removed N graph nodes and deleted temporary staging files. No data was retained.

---

## Self-service upload + graph builder (`/demo`)

The `/demo` page lets a visitor build their own graph from files, with no private data involved:

1. **Start workspace** → isolated, auto-expiring dataset.
2. **Upload files** (CSV or `.xlsx`):
   - **Wells** — `wellcode` (required) + rig, contractor, area, location, wellType, xutm, yutm
   - **Daily reports** — `wellcode`, `date` (YYYY-MM-DD), `summary` (required) + fromPoint, toPoint, mudTypeName, bitType…
   - Column headers are matched case-insensitively with common aliases; downloadable templates are linked on the page.
3. **Graph view** — the *actual* nodes/relationships created are rendered with a locally vendored
   [cytoscape.js](public/vendor/cytoscape.min.js) (no CDN needed), color-coded by label with a legend.
4. **Grid** — imported daily reports preview.
5. **Chat** — ask questions; queries are scoped to the workspace via the `X-Session-Id` header.
6. **Finish** — deletes every node and the temp files.

### Required packages

```
openpyxl          # Excel (.xlsx) parsing
python-multipart  # FastAPI file uploads
```

(Already listed in `requirements.txt`.) The graph library is vendored under `public/vendor/` and
served from `/static/vendor/cytoscape.min.js`, so the page works on fully air-gapped networks.

## Session API reference

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/session/start` | — | Create temp workspace |
| `POST` | `/session/{id}/upload?kind=wells\|reports` | `X-Ingest-Key` if set | Upload CSV/Excel, build graph, return it |
| `GET` | `/session/{id}/graph` | — | Real subgraph (nodes + edges) for the session |
| `POST` | `/session/{id}/ingest` | `X-Ingest-Key` if set | Stage + import one report (single form) |
| `GET` | `/session/{id}/preview` | — | Grid rows for session |
| `POST` | `/session/{id}/end` | — | Delete graph + temp files |
| `GET` | `/templates/{wells\|reports}.csv` | — | Download a starter CSV template |
| `POST` | `/query` | — | Search; scope with `X-Session-Id` header |
| `GET` | `/demo` | — | Full self-service UI (upload + graph + chat) |
| `GET` | `/submit` | — | Simple single-report form (persistent) |
| `GET` | `/static/...` | — | Vendored assets (cytoscape.js, etc.) |

### Start session

```bash
curl -X POST https://rag-api.your-company.com/session/start
```

```json
{
  "sessionId": "a1b2c3d4e5f6",
  "expiresAt": "2025-06-26T11:30:00+00:00",
  "dataset": "session:a1b2c3d4e5f6",
  "ttlMinutes": 30,
  "message": "Temporary workspace created..."
}
```

### Ingest one item

```bash
curl -X POST https://rag-api.your-company.com/session/a1b2c3d4e5f6/ingest \
  -H "Content-Type: application/json" \
  -H "X-Ingest-Key: your-secret" \
  -H "X-Session-Id: a1b2c3d4e5f6" \
  -d '{
    "well": { "wellcode": "DEMO-001", "area": "North" },
    "report": {
      "wellcode": "DEMO-001",
      "date": "2025-06-01",
      "summary": "Drilled 12-1/4 in section. Mud weight 1.25 sg. Bit run completed.",
      "fromPoint": 2100,
      "toPoint": 2150,
      "mudTypeName": "WBM",
      "bitType": "PDC"
    },
    "generate_embedding": true
  }'
```

### Query within session only

```bash
curl -X POST https://rag-api.your-company.com/query \
  -H "Content-Type: application/json" \
  -H "X-Session-Id: a1b2c3d4e5f6" \
  -d '{"question": "What mud was used on DEMO-001?", "answer_mode": "simple"}'
```

The `X-Session-Id` header sets the dataset filter for wells, map, profile, and search — visitors never see each other’s data or your private graph.

### End session

```bash
curl -X POST https://rag-api.your-company.com/session/a1b2c3d4e5f6/end
```

---

## Environment variables (public branch)

Copy `.env.example` and set:

```bash
# Empty Neo4j or dedicated public instance — never point at production private data
NEO4J_URI=bolt://localhost:7687
NEO4J_PASSWORD=...

# Optional global filter when not using per-session header
GRAPH_DATASET=public

# Protect write endpoints on the internet
INGEST_API_KEY=generate-a-long-random-string

# Browser CORS for your website origin
CORS_ALLOWED_ORIGINS=https://www.your-company.com,https://your-company.com

# Injected into /demo and /submit HTML
PUBLIC_API_URL=https://rag-api.your-company.com

# Ephemeral session lifetime
SESSION_TTL_MINUTES=30
```

Restart after changes:

```bat
stop.bat
start.bat
```

---

## Infrastructure options

### Option A — Dedicated public Neo4j (safest)

Use a **fresh Docker volume** with no production import:

```yaml
# docker-compose.public.yml (example override)
services:
  neo4j:
    volumes:
      - neo4j-public-data:/var/lib/neo4j/data
volumes:
  neo4j-public-data:
```

```bash
docker compose -f docker-compose.yml -f docker-compose.public.yml up -d
```

Do **not** run `pipeline.run_pipeline` extract/load from SQL Server on this instance.

### Option B — Same Neo4j, dataset isolation

If you must share one cluster:

- Production nodes: `dataset: production` (or unset)
- Public demo: `dataset: session:<id>` per visitor
- Persistent public submits: `dataset: public` with `GRAPH_DATASET=public` on the API

Queries without `X-Session-Id` respect `GRAPH_DATASET` only.

---

## Security checklist

- [ ] Public API uses HTTPS (nginx / company reverse proxy)
- [ ] `INGEST_API_KEY` set; never expose in client-side JS on untrusted pages (use server-side proxy or same-origin embed)
- [ ] `CORS_ALLOWED_ORIGINS` lists only your domains
- [ ] Production `RDBMS_CONN_STRING` **not** configured on public API host
- [ ] `data/sessions/` is on local disk (gitignored), not a shared NFS without TTL cleanup
- [ ] Rate-limit `/session/start` and `/session/*/ingest` at nginx if needed

---

## Persistent submit (non-ephemeral)

For a simple “submit a report” form without auto-cleanup:

- Embed `GET /submit` or use Streamlit **Submit data**
- Data tagged `dataset: submitted` (or `GRAPH_DATASET`)
- Batch import: `python -m pipeline.ingest_user_data --file data/submissions/example_report.json`

Use ephemeral sessions for **public demos**; use persistent submit for **trusted partners** or internal sandboxes.

---

## File map

| Path | Role |
|------|------|
| `public/demo-session.html` | Demo UI: session, flow diagram, grid, cleanup |
| `public/submit.html` | Single-report persistent form |
| `graph_rag/session_service.py` | Temp volume, staging, Neo4j cleanup |
| `graph_rag/ingest_service.py` | MERGE + embeddings |
| `pipeline/ingest_user_data.py` | CLI batch ingest |
| `data/sessions/<id>/` | Per-user temp staging (runtime, gitignored) |

---

## Quick local test

```bat
start.bat
```

Open:

- Demo session: http://localhost:8002/demo
- Health: http://localhost:8002/health

1. Click **Start my demo session**
2. Submit one or more reports — watch the grid fill
3. Click **End session** — confirm the cleanup message
4. Verify folder removed: `data/sessions/<id>` should not exist

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `/demo` returns 404 | Restart API (`stop.bat` → `start.bat`) |
| Grid empty after ingest | Check browser console; verify `X-Ingest-Key` if configured |
| Query returns private wells | Send `X-Session-Id` or set `GRAPH_DATASET` on public API |
| Sessions not expiring | Ensure traffic hits API (cleanup runs on new `POST /session/start`) |
| CORS error from website | Add origin to `CORS_ALLOWED_ORIGINS` and restart |

---

## Related docs

- [QUICKSTART.md](QUICKSTART.md) — local development
- [RAG_SYSTEM_README.md](RAG_SYSTEM_README.md) — graph RAG architecture
