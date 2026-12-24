# Drilling3 Graph RAG

The local DDR SQL Server database feeds Neo4j directly through a read-only
ODBC connection. FastAPI serves the resulting graph to Streamlit and to the
existing DDR evidence routes.

## Import and run locally

On this Windows host, the importer defaults to the local default SQL Server
instance using Windows authentication and ODBC Driver 17. Set
`RDBMS_CONN_STRING` in the local `.env` if your SQL instance or driver differs.
The connection must select the `Drilling3` database.

Set `NEO4J_URI=bolt://127.0.0.1:7688` and `NEO4J_USER=neo4j` in `.env` and
provide `NEO4J_PASSWORD` there. Use the existing Python environment or install
the dependencies in `requirements.txt`. Run these commands from the project
directory with that environment active.

```powershell
docker compose -f docker-compose.drilling3.yml -p rag-drilling3 up -d
python -m pipeline.import_drilling3 --inspect
python -m pipeline.import_drilling3
python -m pipeline.generate_embeddings
.\start.bat
```

The first import requires an empty Neo4j store and writes the snapshot in one
transaction. For another snapshot, use a new Compose project and an available
host port. The Drilling3 Compose project uses a dedicated data volume.
Neo4j Browser is available at http://127.0.0.1:7475. Use
`bolt://127.0.0.1:7688` when connecting from Browser. The API and Streamlit
listen on loopback ports 8002 and 8501. The initial import provides the starting snapshot. Set
`DRILLING3_SYNC_ENABLED=true` in the local `.env` to enable synchronization
through the FastAPI service.

## Daily and manual synchronization

While FastAPI is running, it starts one scheduled refresh per day at
`DRILLING3_SYNC_TIME` (HH:MM, Asia/Tehran, default 07:00). If it starts later
that day, it catches up on the missed run. A failed refresh is tried again
after 30 minutes and leaves the graph as it was.
The Streamlit sidebar also provides **همگام‌سازی دستی** and shows the last
successful refresh. Both triggers read the live
Drilling3 without holding locks that make DDR saves wait: with `SNAPSHOT`
isolation when the database allows it, otherwise `READ COMMITTED`. In the
second case a save made during the few seconds of reading can be picked up in
part; the next refresh completes it. They reconcile the managed Neo4j
records by their source keys. Records missing from the source are retired
from the active graph, retaining their properties. The refresh rebuilds
embeddings only for new or changed summaries or when an embedding is missing.
Graph and vector changes are committed together. The hosted DDR deployment
needs its own connection and enablement.

## Turning it on and off on a Windows server

`rag.ps1` works on two things: the Neo4j Windows service (`neo4j`) and a
scheduled task named `DDR RAG API` that runs the API at startup. Run it in
PowerShell opened as administrator.

```powershell
.\rag.ps1 status
.\rag.ps1 off
.\rag.ps1 on
```

`off` stops both, frees their memory and keeps them off after a reboot. `on`
starts them, waits until the API answers, and lets them start on their own
again. Nothing is deleted. The desktop scripts (`start.bat`, `stop.bat`) are
separate.

## Mapping

| Drilling3 source | Neo4j projection |
| --- | --- |
| `Drill.BaseForm`, `Drill.Rig`, contractor and well type lookups | `Well`, keyed by persisted `WellCode` and retaining `BaseForm.Id` |
| `Drill.GeneralData` | `DailyDepth` and `Formation` observations with source depth and datum |
| `Drill.SummaryReport` | `ReportSummary` with summary text and next-day plan |
| `Drill.OperationReport` and activity taxonomy | `OperationBlock` with the source operation ID, activity, time and remark. Derived `EventCandidate` records retain their supporting operation. |
| `Drill.MudData`, `Drill.HydraulicBit` | `MudProperties` and `BitRecord` with lookup names |
| `Drill.SurveyData`, `Drill.DirectionalData` | `SurveyStation` and `DirectionalSection` |
| `Drill.BHA`, `Drill.CasingLiner`, `Drill.MorningTour` | `BHAComponent`, `CasingLinerSection` and `MorningTourEntry` |

`DailyReport` groups source records by well and Gregorian report day. It
uses source summary text when available and falls back to operation remarks
and activity text for semantic search. Source rows retain SQL keys and the
original date alongside the converted date. Persian dates stored in SQL
datetime fields are converted in Python because the local
`etl.jalali_date` lookup is empty. Unresolved or suspect dates retain their
well link and date-quality status.

When a day has multiple general-data rows, all depth rows remain attached to
the day. Day-level depth fields are available for days with a single source
row. Event candidates are rule-derived evidence. Personnel, identity,
audit and administrative records are outside this graph projection.


## DDR backend integration

The existing authenticated `POST /oil-ai/evidence/query` route is the
server-to-server entry point for bounded report evidence. The DDR backend
sends the persisted well code, a UTC date window, and the
`oilai-read-evidence/v1` contract identifier. Authenticate the request with
the configured `OILAI_READ_TOKEN` as a bearer token. The route returns
date-scoped citations from the Drilling3 graph. The hosted DDR backend needs a
private route to this API before it can use the local snapshot.


## DDR AI Assistant

RigOxin-Web (DDR) has an **AI Assistant** page that sends each question to
`POST /query` with `answer_mode: "assistant"`. The mode never calls the LLM:

- A question asking for a summary or a report of the well (for example
  **«خلاصه عملیات حفاری را بده»** or “Summarize the drilling operations”)
  gets the fixed-rule report described under Drilling Engineer mode.
- Any other question ranks the selected well's own daily reports by meaning,
  with a word match for reports that have no embedding. Ranking only that
  well's reports avoids the global vector index, whose top matches across all
  wells often contain none from the selected well.
- The well is required. The answer follows the question's language.

DDR sends the persisted well code, an optional Gregorian `date_from` and
`date_to`, and `limit`. On this private graph `/query` needs
`QUERY_API_TOKEN` as a bearer token when the caller is on another machine.
Set the same value in DDR's server-only `GraphRag:Token`. With no token set,
only callers on this machine can ask.

```powershell
curl.exe -X POST http://127.0.0.1:8002/query -H "Content-Type: application/json" `
  -H "Authorization: Bearer $env:QUERY_API_TOKEN" `
  -d '{"question":"Summarize the drilling operations","wellcode":"CK-033","limit":10,"answer_mode":"assistant"}'
```

`GET /health` shows `query_auth`: `bearer`, `loopback_only`, or
`open_public_dataset` for a public demo deployment.

Keep the API on a private address that only the DDR server can reach. The
`/oil-ai/*` read routes, `/wells` and the demo session routes are not covered
by the query token.


## Drilling Engineer mode

In Streamlit, select a well and choose **مهندس حفاری** under **Advanced
search modes**. Ask **«خلاصه عملیات حفاری را بده»** for a Persian report, ask **“Summarize the drilling operations”** for an English report, or
**«وضعیت سیمان برگشتی آستری چه بود؟»** for completion details. Summary requests return a single paragraph. Ask for a detailed report to see the individual sections and completion records. The report
uses all matching days within the date filter. The result limit controls
the number of source days shown under the report. The report follows the question language and displays Persian right-to-left and English left-to-right.

To add casing specification lookups and cement job results to a Drilling3
snapshot imported before this mode was available, run
`python -m pipeline.import_drilling3 --refresh-completion`. This updates those
source records by their SQL keys. A fresh import already includes them.
