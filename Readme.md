# Graph RAG — Drilling Reports

On-premises RAG over a **Neo4j knowledge graph** built from relational drilling data (SQL Server / Oracle exports).

## Architecture

```
Relational DB  →  CSV export  →  Neo4j graph  →  embeddings  →  RAG API  →  Streamlit UI
                     │                │              │
              pipeline/extract   pipeline/load   pipeline/generate_embeddings
```

**Query modes:**
- **Vector (simple)** — semantic search on `DailyReport.summary` embeddings
- **Graph (LLM)** — natural language → Cypher via Ollama, then structured graph traversal

## Drilling3

Use the [Drilling3 setup](docs/Drilling3.md) for the local DDR database and its dedicated Neo4j store. The CSV workflow below applies to the historical Drilling2 export.

## Quick start

```bash
cp .env.example .env          # set NEO4J_PASSWORD
docker compose up -d
pip install -r requirements.txt
start.bat                     # or ./start.sh
```

Open **http://localhost:8501** (Streamlit). API: **http://localhost:8002**.

## Data pipeline

`Well.wellcode` is the graph business well key and comes from persisted DDR
`WellCode`; `BaseForm.Id` is retained as its DDR source key. The loader trims,
uppercases, preserves hyphens, and rejects SQL-console output. Composition from
`FieldName` and `WellNo` is available only through the explicit legacy override.
Finalized imports require the `oil_ai_phase0_v1` manifest from corrected,
read-only Drilling2 views and quarantine invalid/unresolved date rows.

```bash
# 1. Export corrected/versioned read-only Drilling2 views
python -m pipeline.extract_from_rdbms --output-dir graph-db/import --confirmed-corrected-views

# 2. Load CSV → Neo4j graph
python -m pipeline.load_graph

# Optional: backfill operation/event-candidate evidence for an existing graph
python -m pipeline.extract_operations

# 3. Generate embeddings (all-MiniLM-L6-v2, 384-dim)
python -m pipeline.generate_embeddings

# Or run all steps:
python -m pipeline.run_pipeline --step all
```

## Graph schema

| Node | Key properties |
|------|----------------|
| `Well` | wellcode, rig, contractor, area, location, startDate, endDate |
| `DailyReport` | wellcode, date, summary, dailyReport, fromPoint, toPoint, embedding |
| `OperationBlock` | id, wellcode, date, activity_path, description, source_text, confidence |
| `EventCandidate` | id, wellcode, date, event_family_candidate, event_type_candidate, confidence, source_text |
| `MudProperties` | mudTypeName, minWeight, maxWeight |
| `BitRecord` | BitTypeCode, FromPoint, ToPoint |

Relationships: `HAS_DAILY_REPORT`, `USED_MUD`, `USED_BIT`, `NEXT_DAY`, etc.

## Project layout

```
graph_rag/          # API, config, query service, embeddings
pipeline/           # RDBMS → CSV → Neo4j → embeddings
streamlit_app.py    # UI
graph-db/import/       # CSV data + APOC scripts
tests/              # Integration tests (test_*.py at repo root)
```

## Configuration

All settings via `.env` — see `.env.example`.

| Variable | Default | Purpose |
|----------|---------|---------|
| `NEO4J_URI` | bolt://localhost:7687 | Graph database |
| `OLLAMA_HOST` | http://localhost:11434 | LLM for Cypher + answers |
| `EMBEDDING_MODEL` | all-MiniLM-L6-v2 | Must match vector index (384-dim) |
| `API_PORT` | 8002 | FastAPI port |

## Docs

- [QUICKSTART.md](QUICKSTART.md) — running and troubleshooting
- [RAG_SYSTEM_README.md](RAG_SYSTEM_README.md) — API details
- [EMBEDDINGS_README.md](EMBEDDINGS_README.md) — embedding generation notes
- [STREAMLIT_UI_GUIDE.md](STREAMLIT_UI_GUIDE.md) — UI guide
