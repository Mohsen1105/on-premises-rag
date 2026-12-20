# STANDARD RETURN FORMAT — SYSTEM: graph

**Introspection date:** 2026-07-02  
**Source:** Live Neo4j 5.15 (`CALL db.labels()`, `apoc.meta.nodeTypeProperties()`, `apoc.meta.relTypeProperties()`, pattern counts, examples) + ETL code (`pipeline/extract_from_rdbms.py`, `pipeline/load_graph.py`, `graph_rag/object_schema.py`) + exported CSV headers (`graph-db/import/*.csv`).  
**RDBMS:** `RDBMS_CONN_STRING` not configured — relational schema below is from **exported CSV column headers** and ETL queries (not live `information_schema`).

**DDR-derived?** **Mostly yes.** Bulk ETL populates `Well`, `DailyReport`, `MudProperties`, `BitRecord`, and dimension nodes. **Exceptions flagged below.**

---

## 1. GRAPH STORE

**Engine:** Neo4j **5.15 Community** — property graph (Bolt). APOC enabled. **Not RDF.**

### 1.1 Node labels — properties, types, counts, canonical feed

| Label | Count | Property (type) | Canonical entity |
|---|---:|---|---|
| **Well** | 6,308 | `wellcode` (String) ★ | **WELL_SOURCE_MAP** |
| | | `rig`, `contractor`, `area`, `location`, `wellType`, `wellProfile`, `wellSit`, `wellFinishType`, `companyName`, `productiveCompany` (String) | WELL_SOURCE_MAP (attributes) |
| | | `startDate`, `endDate`, `spudDate`, `releaseDate` (Date) | WELL_SOURCE_MAP |
| | | `drillingStartDepth`, `projectTD`, `kopDeepeningDepth`, `xutm`, `yutm` (Double) | WELL_SOURCE_MAP |
| | | `estimatedRigDays` (Long), `isIPC` (Boolean), `created_at` (DateTime) | WELL_SOURCE_MAP / graph-added |
| **DailyReport** | 609,703 | `wellcode` (String), `date` (Date) ★ composite key | Document instance + **KNOWLEDGE_NODE** |
| | | `dailyReport` (String) | **Operation details** (DDR `DailyReport` col) |
| | | `summary` (String) | **KNOWLEDGE_NODE** (embedded) |
| | | `fromPoint`, `toPoint`, `morningDepth` (Double) | Operation depth metrics |
| | | `wellSiteSupt`, `opnSupt`, `contractorToolPusher1`, `contractorToolPusher2` (String) | Operation personnel |
| | | `embedding` (DoubleArray, 384), `embeddedAt` (DateTime), `needsEmbedding` (Boolean) | **KNOWLEDGE_NODE** (graph-added) |
| | | `summaryLength` (Long), `hasValidDate` (Boolean), `created_at` (DateTime) | graph-added QA |
| **MudProperties** | 561,653 | `wellcode`, `date` ★, `mudTypeName` (String), `minWeight`, `maxWeight`, `viscosity` (Double) | — (ops fact) |
| **BitRecord** | 460,079 | `wellcode`, `date` (Date) ★, `BitTypeCode`, `BitSizeCode`, `FromPoint`, `ToPoint`, `BitHour`, `BitNo`, `BitReRun`, `BitSerialNo`, `HoleSize`, `HydraulicNo`, `hydraulicType`, `MinRPM`, `MaxRPM`, `MinWeight`, `MaxWeight`, `NozzleSize`, `TFA`, `OrderId` (String) | — (ops fact) |
| **Formation** | 529,960 | `recordId` (String) ★, `formationCode`, `formationName`, `lithology`, `serial` (String), `depthPoint` (Double), `date` (Date) | **FORMATION** |
| | | `source`, `dataset`, `createdAt`, `createdBy`, `updatedAt`, `updatedBy` | ⚠️ graph-added (manual import) |
| **Area** | 11 | `name` (String), `created_at` (DateTime) | — |
| **Rig** | 214 | `rigId` (String), `created_at` (DateTime) | — |
| **Contractor** | 38 | `name`, `companyName` (String), `created_at` (DateTime) | — |
| **BitType** | 0 | `code`, `bitName`, `description`, `bitType` (schema/constraint only) | — |
| **Lesson** | 0 | `id` ★, `title`, `text`, `category`, `severity`, `embedding` (when created) | **KNOWLEDGE_NODE** (registry; empty) |
| **Event** | 0 | `id` ★, `type`, `text`, `depth` (Double), `date` (Date), `severity`, `embedding` (when created) | **KNOWLEDGE_NODE** / Event (registry; empty) |
| **Document** | 0 | `id` ★, `title`, `url`, `text`, `docType`, `embedding` (when created) | Document ref (registry; empty) |
| **ChangeLog** | 3 | `op`, `label`, `target`, `actor`, `before`, `after`, `ts` | ⚠️ **NOT DDR** (audit) |

★ = uniqueness constraint key

### 1.2 Relationship types — direction, endpoints, properties

**All 9 live relationship types have zero relationship properties** (`apoc.meta.relTypeProperties()` returns null for all).

| Type | Direction | From → To | Count | Canonical feed |
|---|---|---|---:|---|
| `HAS_DAILY_REPORT` | → | Well → DailyReport | 609,504 | WELL_SOURCE_MAP linkage |
| `NEXT_DAY` | → | DailyReport → DailyReport | 603,291 | graph-derived sequence |
| `USED_MUD` | → | DailyReport → MudProperties | 559,066 | Operation facts |
| `USED_BIT` | → | DailyReport → BitRecord | 458,065 | Operation facts |
| `IN_FORMATION` | → | DailyReport → Formation | 527,804 | FORMATION linkage |
| `PENETRATED_IN` | → | Formation → Well | 529,960 | FORMATION ↔ WELL_SOURCE_MAP |
| `LOCATED_IN` | → | Well → Area | 6,306 | WELL_SOURCE_MAP |
| `DRILLED_BY` | → | Well → Rig | 6,295 | WELL_SOURCE_MAP |
| `CONTRACTED_TO` | → | Well → Contractor | 5,927 | WELL_SOURCE_MAP |

**Registry-defined, 0 edges:** `LEARNED_FROM`, `ABOUT_WELL`, `ADDRESSES`, `OCCURRED_IN`, `ON_WELL`, `DESCRIBES`, `REFERS_TO`.

### 1.3 Indexes & constraints (live)

- **Unique:** `Well.wellcode`, `(DailyReport.wellcode, date)`, `(MudProperties.wellcode, date)`, `(BitRecord.wellcode, fDate)`, `Formation.recordId`, `Lesson.id`, `Event.id`, `Document.id`
- **Vector:** `dailyReportEmbeddings` (384-dim cosine on `DailyReport.embedding`); `lessonEmbeddings`, `eventEmbeddings`, `documentEmbeddings` (defined, unused)

---

## 2. KEY NODES

### 2.1 Well → **WELL_SOURCE_MAP**

**Id property:** `wellcode` (String, UNIQUE)

**Format:** `<2–4 uppercase letters>-<digits>[optional alpha suffix]`  
**Examples:** `AJ-182`, `AB-402WO1`, `GS-004`

**DDR crosswalk:** `Well.wellcode` = RDBMS **`WellCode`** copied **verbatim** (no transform in bulk ETL). This is the join key to DDR `well_id` / `WellCode`.

**Live example (`AJ-182`):**
```json
{
  "wellcode": "AJ-182",
  "rig": "FA41",
  "contractor": "NIDC",
  "area": "6",
  "location": "W190S",
  "wellType": "Development",
  "wellProfile": "Vertical",
  "wellSit": "Oil well",
  "productiveCompany": "Aghajari",
  "companyName": "NIDC",
  "spudDate": "2007-04-21",
  "startDate": "2007-04-14",
  "endDate": "2007-06-24",
  "releaseDate": "2007-06-24",
  "projectTD": 2804.0,
  "drillingStartDepth": 0.0,
  "xutm": 372729.3,
  "yutm": 3419643.24,
  "estimatedRigDays": 72,
  "isIPC": false
}
```

⚠️ One bogus node `wellcode="(6306 rows affected)"` exists — exclude from crosswalk.

---

### 2.2 Operation → **`DailyReport` (no separate label)**

Operation is **not** a node label. It is carried on the daily report node:

| DDR source | Graph property | Role |
|---|---|---|
| `DailyRemarks.DailyReport` | `DailyReport.dailyReport` | **Structured operation log** |
| `DailyRemarks.Summary` | `DailyReport.summary` | Narrative remarks |
| `DailyGeneralData.FromPoint/ToPoint/MorningDepth` | `fromPoint/toPoint/morningDepth` | Depth metrics |
| `DailyGeneralData.WellSiteSupt/OPNSupt/Cont_T_Push1/2` | supervisor fields | Personnel |

**Coverage:** 609,703 / 609,703 rows have `dailyReport` and `summary` (never identical).

**Block format** (repeated, `###`-separated):
```
Operation Details: {category path} # Description: {text}
```

**Live example** (`RR-001EXP`, `1962-04-11`):
```json
{
  "wellcode": "RR-001EXP",
  "date": "1962-04-11",
  "fromPoint": 3287.41,
  "toPoint": 3287.41,
  "morningDepth": 0.0,
  "dailyReport": "Operation Details: Drilling/Drilling Time/Rig Accessory/Mud System/Mud Pumps # Description: SQUEEZED 30 BBLS 92 PCF.MUD DOWN ANNULUS... ### Operation Details: ...",
  "summary": "SQUEEZED 30 BBLS 92 PCF.MUD DOWN ANNULUS MIXED+WEIGHTED UP 1000 BBLS 92 PCF MUD WITH 14 LB/BBL LOST CIRC MATERIAL...",
  "summaryLength": 2101,
  "hasValidDate": true,
  "embedding": "<384 floats>"
}
```

**Canonical:** Operation text → stored on `DailyReport`; narrative search → **KNOWLEDGE_NODE** via `summary` only (not `dailyReport`).

---

### 2.3 Event/Problem → **no production nodes**

`Event` label exists (0 instances). Problems/NPT appear as **unstructured text** in `DailyReport.summary` and `DailyReport.dailyReport`, not as typed Event nodes.

**Registry schema (when created):**
```json
{
  "id": "<user-assigned>",
  "type": "stuck pipe | losses | NPT | ...",
  "text": "<embedded description>",
  "depth": 2874.0,
  "date": "2022-12-14",
  "severity": "high"
}
```
Links: `(Event)-[:OCCURRED_IN]->(DailyReport)`, `(Event)-[:ON_WELL]->(Well)`.

---

### 2.4 Formation → **FORMATION**

**Id property:** `recordId` = `{WellCode}|{fDate}|{Serial}|`

**Live example:**
```json
{
  "recordId": "LL-015WO1|1957-03-03|1|",
  "formationCode": "079",
  "formationName": "Asmari",
  "lithology": "No Sample",
  "depthPoint": 0.0,
  "serial": "1",
  "date": "1957-03-03",
  "source": "manual",
  "createdBy": "admin"
}
```

⚠️ **529,960 nodes, all `source='manual'`** — imported via formation CSV, **not** bulk DDR ETL. DDR column mapping: `FormCode`→`formationCode`, `FormLat`→`formationName`, `LithoLat`→`lithology`.

---

### 2.5 Lesson → **KNOWLEDGE_NODE (empty)**

0 instances. Registry schema:
```json
{
  "id": "<user-assigned>",
  "title": "...",
  "text": "<embedded body>",
  "category": "...",
  "severity": "info|low|medium|high|critical"
}
```
Links: `(Lesson)-[:LEARNED_FROM]->(DailyReport)`, `(Lesson)-[:ABOUT_WELL]->(Well)`, `(Lesson)-[:ADDRESSES]->(Event)`.

---

### 2.6 Document (reference) → **empty label; DailyReport is DDR surrogate**

0 `Document` nodes. Each `DailyReport` row is the daily document reference: key `(wellcode, date)`.

Registry schema (when created):
```json
{
  "id": "<user-assigned>",
  "title": "...",
  "url": "...",
  "text": "<embedded extract>",
  "docType": "..."
}
```
Links: `(Document)-[:DESCRIBES]->(Well)`, `(Document)-[:REFERS_TO]->(DailyReport)`.

---

## 3. LESSON / KNOWLEDGE NODES → KNOWLEDGE_NODE

| Surface | Count | Structure | Link to Event/Problem |
|---|---:|---|---|
| **`DailyReport.summary` + `embedding`** | 609,700 embedded | 384-dim MiniLM (`all-MiniLM-L6-v2`), index `dailyReportEmbeddings` | **No Event nodes.** Problems implicit in summary/dailyReport text |
| **`DailyReport.dailyReport`** | 609,703 populated | Structured operation blocks | Same — text only, **not vector-indexed** |
| **`Lesson.text` + `embedding`** | 0 | Registry + `lessonEmbeddings` index | `(Lesson)-[:ADDRESSES]->(Event)` when both exist |
| **`Event.text` + `embedding`** | 0 | Registry + `eventEmbeddings` index | Event node **is** the typed problem |
| **`Document.text` + `embedding`** | 0 | Registry + `documentEmbeddings` index | — |
| **`Formation.*`** | 529,960 | Structured facts, **no embedding** | — |

**Production KNOWLEDGE_NODE contribution today:** `DailyReport.summary` embeddings only.

---

## 4. FORMATION NAMING — distinct `formationName` (72 values, live)

```
000, 752, Ab Deraz, Abtalkh, Adaiyah, Aghajari, Aghajari(Lahbari Mbr.),
As.Fm.(Rep1), As.Fm.(Rep2), Asmari, Asmari (Rep.), Atamir, Baghamshah,
Bakhtyari, Bangestan Group, C.R, CAP ROCK, Chehel Kaman, Darian, Dariyan,
Dashtak, Fahliyan, Gachsaran, Gachsaran-3-2, Gachsaran-6-2, Gachsaran-7-2,
Gachsaran-Mbr.2, Gachsaran-Mbr.3, Gachsaran-Mbr.4, Gachsaran-Mbr.4-2,
Gachsaran-Mbr.5, Gachsaran-Mbr.6, Gachsaran-Mbr.7, Gachsaran-Mbr4-3,
Gadvan, Garau, Gotnia, Gs.Fm.(Rep), Gurpi, Hith, Ilam, Jahrum, Kalat,
Kangan, Kazhdumi, Khanghiran, LF, Lower Gurpi, Lower Khami, Lower-Gurpi,
Mansouri, Mishan, Mishan (Rep), Mishan (based on forecast), Mishan(Rep),
Mus, Neyriz, Pabdeh, Pabdh& Gurpi, Pb.(Rep), Sanghaneh, Sargelu,
Sargelu Fm. (Rep.), Sarvak, Surmeh, Sv.(Rep), TARBUR, Tirghan, Triassic,
Upper Gurpi, gurpi, kashkan
```

**Also on node:** `formationCode` (78 distinct, e.g. `079`), `lithology` (30+ distinct, e.g. `Limestone`, `Dolomite`, `No Sample`, `Anhydratic Claystone`).

**Reconciliation flags:** casing dupes (`Gurpi`/`gurpi`), abbreviations (`As.Fm.(Rep1)`), member suffixes (`Gachsaran-Mbr.4-2`), numeric names (`000`, `752`).

---

## 5. RELATIONAL SOURCE

**Engine:** SQL Server (`RDBMS_DATABASE=drilling`, ODBC). **Live DDL not queried** — schema from ETL queries + exported CSV headers.

### 5.1 Tables / columns (inferred from exports)

| Table | Columns (from export) | Types (inferred) |
|---|---|---|
| **DailyGeneralData** | `WellCode`, `fDate`, `FromPoint`, `ToPoint`, `MorningDepth`, `DrillingTime`, `WellSiteSupt`, `OPNSupt`, `Cont_T_Push1`, `Cont_T_Push2` | PK composite `(WellCode, fDate)` |
| **DailyRemarks** | `WellCode`, `fDate`, `DailyReport`, `Summary` | PK composite `(WellCode, fDate)` |
| **MudProperties** | `WellCode`, `fDate`, `FromPoint`, `ToPoint`, `MudTypeName`, `Viscosity`, `MinWeight`, `MaxWeight` (+ 30+ additional cols in full export) | PK composite `(WellCode, fDate)` |
| **BitRecords** | `WellCode`, `fDate`, `BitTypeCode`, `BitSizeCode`, `FromPoint`, `ToPoint`, `BitNo`, `BitHour`, `HydraulicType`, `HydraulicNo`, `HoleSize`, … (40+ cols) | PK composite `(WellCode, fDate, OrderId?)` |
| **BitTypes** | `BitTypeCode`, `BitName`, `Description`, `BitType` | Lookup by `BitTypeCode` |
| **Formation** (DDR) | `WellCode`, source/date contract, source formation/lithology IDs and names, `DepthValue`, `DepthUnit`, `DepthDatum` | Finalized bulk export/import plus guarded manual CSV import |

### 5.2 ETL mapping rules

| RDBMS table.column | → Neo4j |
|---|---|
| `DailyGeneralData.WellCode` | `Well.wellcode` (MERGE) |
| `DailyGeneralData.fDate` + depths + supervisors | `DailyReport.date`, `fromPoint`, `toPoint`, `morningDepth`, supervisor props |
| `DailyRemarks.DailyReport` | `DailyReport.dailyReport` |
| `DailyRemarks.Summary` | `DailyReport.summary` |
| `MudProperties.*` | `MudProperties` node; `(DailyReport)-[:USED_MUD]->` |
| `BitRecords.*` ⋈ `BitTypes.*` | `BitRecord` node; `(DailyReport)-[:USED_BIT]->` |
| Well master (extended load) | `Well.*` metadata; `(Well)-[:LOCATED_IN]->(Area)`, `[:DRILLED_BY]->(Rig)`, `[:CONTRACTED_TO]->(Contractor)` |
| Formation CSV columns | `Formation` node; `(Formation)-[:PENETRATED_IN]->(Well)`; `(DailyReport)-[:IN_FORMATION]->(Formation)` |
| — (derived) | `(DailyReport)-[:NEXT_DAY]->(DailyReport)` per well/date sequence |
| — (post-load) | `DailyReport.embedding` from `summary` via `pipeline/generate_embeddings.py` |

### 5.3 Fields graph adds (NOT in DDR)

| Field | Where | Purpose |
|---|---|---|
| `embedding`, `embeddedAt`, `needsEmbedding` | DailyReport | Vector RAG |
| `summaryLength`, `hasValidDate`, `created_at` | DailyReport | QA / metadata |
| `NEXT_DAY` relationships | DailyReport chain | Temporal ordering |
| `Well.startDate` / `endDate` | Well | Derived from report date range |
| `recordId`, `source`, `createdAt/By`, `updatedAt/By`, `dataset` | Formation | Import provenance |
| `ChangeLog.*` | ChangeLog nodes | Manual edit audit |

---

## 6. CONVENTIONS

| Aspect | Treatment |
|---|---|
| **Units** | ✅ Inherited unchanged from DDR. Depths as numeric (meters implied by DDR). Mud weights as DDR values. Hole sizes as fractional-inch strings on BitRecord. |
| **Depth datum** | Not stored explicitly. Graph carries DDR depth values as-is. |
| **Timezone** | `fDate` → Neo4j **`Date`** only (`text[:10]` truncation). No time component stored. Invalid placeholders exist (e.g. `1900-01-01`, `hasValidDate=false`). |
| **Transformations** | Date truncation; optional `wellcode.strip().upper()` on user ingest; `NEXT_DAY` sequencing; Well date aggregation; embedding generation on `summary`; Formation `recordId` synthesis. **No unit/datum conversion.** |

---

## Provenance summary

| Component | DDR-derived? | Canonical target |
|---|---|---|
| `Well.wellcode` | ✅ Yes | **WELL_SOURCE_MAP** |
| `DailyReport.summary` + `embedding` | ✅ Yes | **KNOWLEDGE_NODE** |
| `DailyReport.dailyReport` | ✅ Yes | Operation details (text, not embedded) |
| `Formation.*` (529,960 nodes) | ⚠️ DDR **data shape**, **manual import** (`source='manual'`) | **FORMATION** |
| `Lesson` / `Event` / `Document` | ❌ Manual only (0 nodes) | **KNOWLEDGE_NODE** (when populated) |
| `ChangeLog` | ❌ System audit | — |
| Typed `Operation` / `Event` nodes | ❌ Not present | — |
 
---

## Phase 0 Hardening Update

- `Well.wellcode` is the normalized persisted DDR `WellCode` business key. `BaseForm.Id` is the source key. Composing `FieldName + '-' + WellNo` is restricted to the explicit reviewed-legacy loader mode.
- Normalization is centralized in `graph_rag.wellcodes.normalize_wellcode`: trim, uppercase, preserve hyphens, and reject row-count, completion-time, command-completion, and equivalent SQL-console output.
- Finalized loading requires the versioned `oil_ai_phase0_v1` manifest from corrected read-only Drilling2 views. Source date/calendar and Gregorian date remain separate; invalid/unresolved rows are quarantined.
- Evidence provenance uses `source_system`, `source_table` or `source_object`, `source_key` when genuinely preserved, `source_wellcode`, `source_date`, `source_calendar`, `date_quality_status`, `load_batch_id`, `loaded_at`, and `provenance_status`. Legacy rows without exact lineage are `partial_legacy`; missing source keys are never synthesized.
- Formation/lithology evidence preserves source IDs/names and depth value/unit/datum without conversion.
- `DailyReport.dailyReport` and `DailyReport.summary` remain the original legacy evidence. Parsed `OperationBlock` nodes are linked by `(:DailyReport)-[:HAS_OPERATION_BLOCK]->(:OperationBlock)` and to a resolvable Well by `ON_WELL`.
- `EventCandidate` is non-canonical evidence with rule/term matches, confidence, `is_candidate = true`, and `canonical_status = 'candidate'`; it is linked to its source block by `EVIDENCED_BY`. Phase 0 creates no canonical `Event` nodes.
