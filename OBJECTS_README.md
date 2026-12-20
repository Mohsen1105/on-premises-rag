# Extensible Graph Objects (add & edit custom objects)

This adds a **config-driven object layer** on top of the DDR-derived graph so you can
add and edit new node types (e.g. `Formation`, `Lesson`, `Event`, `Document`) — and,
when explicitly enabled, make **guarded, audited edits** to the DDR nodes themselves.

Nothing here changes how the bulk DDR pipeline builds `Well` / `DailyReport` /
`MudProperties` / `BitRecord` / `BitType`. New objects are tagged with provenance and
isolated from the public/demo dataset scope.

## Components

| File | Role |
|---|---|
| `graph_rag/object_schema.py` | **Registry** — the source of truth for object types, properties, relationships, and embeddings. Add a type here. |
| `graph_rag/object_csv.py` | **CSV/Excel parser** + downloadable templates |
| `graph_rag/object_service.py` | Generic CRUD, linking, provenance, guarded DDR edits, audit, auto-embedding |
| `graph_rag/api.py` | `/schema/objects` + `/objects/*` endpoints (admin-key guarded) |
| `streamlit_app.py` | **Graph editor** page (Browse/Edit, Create, Link, guarded DDR edit) |
| `scripts/backup_neo4j.ps1` / `restore_neo4j.ps1` | Full DB dump/restore (Docker) |
| `scripts/backup_objects.py` | Portable JSON backup of the manual layer + audit |
| `test_object_crud.py` | Registry/validation unit tests + CRUD integration test |

## Add a new object type (no new code)

Add an entry in `graph_rag/object_schema.py`:

```python
_seed(ObjectType(
    label="Casing",
    id_key="id",
    properties=(
        PropertySpec("id", "str", required=True),
        PropertySpec("size", "str"),
        PropertySpec("setDepth", "float"),
    ),
    embed_field=None,                       # set a text field name to make it searchable
    relationships=(
        RelationshipRule("RUN_IN", "out", "Well", "(Casing)-[:RUN_IN]->(Well)"),
    ),
))
```

Restart the API. A uniqueness constraint (and a vector index if `embed_field` is set)
is created automatically, and the type appears in the editor UI.

## Configuration (`.env`)

```
ADMIN_API_KEY=...        # required header X-Admin-Key for all writes (empty = no auth, local only)
MANUAL_DATASET=          # dataset tag for manual objects (empty = visible in the private graph)
ALLOW_DDR_EDIT=false     # must be true to edit/delete DDR-derived nodes (always audited)
```

## API

| Method | Path | Notes |
|---|---|---|
| GET | `/schema/objects` | The registry (drives the UI) |
| POST | `/objects` | Create: `{label, properties, links?}` |
| GET | `/objects/{label}` | List (`?search=&limit=&skip=`) |
| GET | `/objects/{label}/{id}` | Fetch one (`?id_key=` to override) |
| PATCH | `/objects/{label}` | Update: `{key, properties, allowDdrEdit?}` |
| DELETE | `/objects/{label}` | Delete: `{key, allowDdrEdit?}` |
| POST | `/objects/{label}/link` | `{key, link:{relType,targetLabel,targetKey}}` |
| POST | `/objects/{label}/unlink` | same body as link |
| POST | `/objects/{label}/import` | **CSV/Excel upload** (`multipart/form-data`, field `file`) |
| GET | `/templates/objects/{label}.csv` | Download CSV template for that object type |

### CSV import

1. Download a template: `GET /templates/objects/Lesson.csv`
2. Fill rows (property columns + optional link columns)
3. Upload: `POST /objects/Lesson/import` with the file

**Property columns** — match registry names (`id`, `title`, `text`, …); headers are case-insensitive and accept snake_case.

**Optional link columns** (attach each row to existing graph nodes):

| Column | Links to |
|---|---|
| `linkWellcode` | First Well relationship (e.g. `ABOUT_WELL`, `ON_WELL`) |
| `linkReportWellcode` + `linkReportDate` | First DailyReport relationship (e.g. `LEARNED_FROM`) |
| `linkEventId` | First Event relationship (e.g. `ADDRESSES`) |
| `linkRelType` | Override which relationship type when several target the same label |

Example `Lesson` CSV:

```csv
id,title,text,linkWellcode,linkReportWellcode,linkReportDate
L-001,Control Asmari losses,Reduce MW before fractured zone.,GS-004,GS-004,1929-07-28
```

In **Streamlit → Graph editor → Import CSV**: pick the object type, download the template, upload your file.

```bash
curl -X POST "localhost:8002/objects/Lesson/import" \
  -H "X-Admin-Key: $KEY" \
  -F "file=@lessons.csv"
```

```bash
curl -X POST localhost:8002/objects -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" -d '{
  "label":"Lesson",
  "properties":{"id":"L-001","title":"Avoid losses in Asmari","text":"Reduce mud weight before entering the fractured zone."},
  "links":[{"relType":"LEARNED_FROM","targetLabel":"DailyReport","targetKey":{"wellcode":"GS-004","date":"1929-07-28"}}]
}'
```

## Embeddings — what gets embedded?

| Object type | Embeddings on import? | Why |
|---|---|---|
| `DailyReport` | Yes (bulk pipeline) | `summary` text — main RAG semantic search |
| `Lesson`, `Event`, `Document` | Yes | `text` field has `embedField` in registry |
| **`Formation`** | **No** | No text embed field — stored as structured graph facts only |

Formation import only creates nodes and relationships; it does **not** call the embedding model.

## Every object must be linked

Creating an object **requires at least one relationship to an existing node** (a
custom object or a DDR `Well`/`DailyReport`/`Event`). This keeps the graph connected —
no orphan nodes.

- Enforced for the API (`POST /objects`), CSV import, and the Streamlit editor.
- Creation is **atomic**: if the link target does not exist, the whole operation rolls
  back and no node is left behind (HTTP 404 `ObjectNotFound`).
- Missing link on create → HTTP 400 listing the allowed relationships.
- Toggle with `REQUIRE_OBJECT_LINK` in `.env` (default `true`). Set `false` only if you
  intentionally want to allow standalone nodes.

```jsonc
// POST /objects  — link is required
{
  "label": "Formation",
  "properties": {"name": "Asmari", "topDepth": 1200},
  "links": [{"relType": "PENETRATED_IN", "targetLabel": "Well", "targetKey": {"wellcode": "GS-004"}}]
}
```

For CSV, every row must carry a link column (`linkWellcode`, or `linkReportWellcode` +
`linkReportDate`, or `linkEventId`); rows without a valid link are rejected.

**Formation CSV** uses the DDR export headers directly (no separate link columns):

```csv
WellCode,fDate,Serial,DepthPoint,FormationCode,FormationName,LithologyName
GS-004,1929-07-28,1,1200.0,FRM-001,Asmari,Limestone
```

- `WellCode` + `fDate` auto-link to `Well` and `DailyReport`
- `recordId` is generated as `{WellCode}|{fDate}|{Serial}|` so rows do not merge across wells/dates

## Safety model

- **DDR data is immutable by default.** `PROTECTED_LABELS` (Well, DailyReport, MudProperties,
  BitRecord, BitType) cannot be created via this layer, and edits/deletes require both
  `ALLOW_DDR_EDIT=true` and an explicit `allowDdrEdit` flag in the request.
- **Every write is audited** to `(:ChangeLog {op,label,target,actor,before,after,ts})`,
  preserving original values so DDR edits are reversible.
- **Provenance**: manual objects carry `source='manual'`, `dataset`, `createdAt/By`,
  `updatedAt/By`; DDR edits also get `manualEdit=true`.
- **Dataset isolation**: manual objects respect the existing dataset filter, so public/demo
  sessions never see private edits.

## Backup before enabling writes

```powershell
./scripts/backup_neo4j.ps1                 # full Docker dump -> ./backups
python -m scripts.backup_objects           # portable JSON of the manual layer + audit
```

## Search integration

`Lesson` / `Event` / `Document` text is embedded (384-dim, cosine) and their vector indexes
are searched alongside `DailyReport` in `run_vector_query`, so manually captured knowledge
surfaces in Assistant answers.

## Tests

```bash
pip install pytest
pytest test_object_crud.py -v      # registry/validation always run; CRUD test skips if Neo4j is down
```
