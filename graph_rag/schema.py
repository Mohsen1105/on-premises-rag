"""Neo4j graph schema — relational drilling data modelled as a knowledge graph."""

NEO4J_SCHEMA = """
Node Labels:
- Well: Properties: wellcode (String, unique), rig (String), contractor (String), area (String), wellType (String), location (String), startDate (Date), endDate (Date), spudDate (Date), xutm (Double), yutm (Double)
- DailyReport: Properties: wellcode (String), date (Date, unique with wellcode), summary (String), fromPoint (Double), toPoint (Double), morningDepth (Double), embedding (DoubleArray), needsEmbedding (Boolean)
- OperationBlock: Properties: id (String, unique), wellcode (String), date (Date), activity_path (String), description (String), source_text (String), confidence (Float)
- EventCandidate: Properties: id (String, unique), wellcode (String), date (Date), event_family_candidate (String), event_type_candidate (String), confidence (Float), source_text (String), canonical_status='candidate'
- MudProperties: Properties: wellcode (String), date (Date), mudTypeName (String), minWeight (Double), maxWeight (Double), viscosity (Double)
- BitRecord: Properties: wellcode (String), date (Date), BitTypeCode (String), bitName (String), bitType (String), description (String), BitSizeCode (String), FromPoint (String), ToPoint (String), BitHour (String), MinRPM (String), MaxRPM (String)
  Query bits by matching BitRecord.wellcode directly. Return bitName / description / bitType — not BitTypeCode — when available.
- BitType: Properties: code (String, unique), bitName (String), description (String), bitType (String) — lookup table keyed by BitTypeCode
- Rig: Properties: rigId (String)
- Contractor: Properties: name (String), companyName (String)
- Area: Properties: name (String)

Drilling3 additions:
- DailyDepth: fromPoint, toPoint, morningDepth (Double, meters), depth_datum. DailyReport.depthRecordCount shows how many source rows are available. When it exceeds one, use the attached DailyDepth rows for depths.
- ReportSummary: summary, summaryDescription, nextDayPlan (String).
- Native OperationBlock: start_time, end_time (String, Iran local time), duration_minutes (Integer), activity_id, activity_status, company.
- SurveyStation: MD, TVD, INCL, AZ, NS, EW, VS, DLS (Double).
- DirectionalSection, BHAComponent, CasingLinerSection, MorningTourEntry: supported Drilling3 report records.
- CementJob: jobType, stringSize, stringDepth, cementReturn, heightInsideCasing, heightOnLinerLap, cementLoss, jobFailed, failReason.
- Formation: formationName, lithology, depthPoint, depth_unit, depth_datum.
- Drilling3Record: shared label for source rows, with id, baseFormId, sourceId, source_date, source_calendar, date_quality_status. A missing date has no DailyReport link.

Relationships:
- (DailyReport)-[:HAS_DAILY_DEPTH]->(DailyDepth)
- (DailyReport)-[:HAS_SUMMARY]->(ReportSummary)
- (DailyReport)-[:HAS_SURVEY_STATION]->(SurveyStation)
- (DailyReport)-[:HAS_DIRECTIONAL_SECTION]->(DirectionalSection)
- (DailyReport)-[:HAS_BHA_COMPONENT]->(BHAComponent)
- (DailyReport)-[:HAS_CASING_LINER_SECTION]->(CasingLinerSection)
- (DailyReport)-[:HAS_CEMENT_JOB]->(CementJob)
- (DailyReport)-[:HAS_MORNING_TOUR]->(MorningTourEntry)
- (DailyReport)-[:IN_FORMATION]->(Formation)-[:PENETRATED_IN]->(Well)
- (Drilling3Record)-[:ON_WELL]->(Well)
- (Well)-[:HAS_DAILY_REPORT]->(DailyReport)
- (DailyReport)-[:NEXT_DAY]->(DailyReport)
- (Well)-[:LOCATED_IN]->(Area)
- (Well)-[:DRILLED_BY]->(Rig)
- (Well)-[:CONTRACTED_TO]->(Contractor)
- (DailyReport)-[:USED_MUD]->(MudProperties)
- (DailyReport)-[:USED_BIT]->(BitRecord)
- (DailyReport)-[:HAS_OPERATION_BLOCK]->(OperationBlock)
- (DailyReport)-[:HAS_EVENT_CANDIDATE]->(EventCandidate)
- (EventCandidate)-[:EVIDENCED_BY]->(OperationBlock)
- (OperationBlock)-[:ON_WELL]->(Well)
- (EventCandidate)-[:ON_WELL]->(Well)
"""

CONSTRAINTS_CYPHER = """
CREATE CONSTRAINT well_wellcode IF NOT EXISTS
FOR (w:Well) REQUIRE w.wellcode IS UNIQUE;

CREATE CONSTRAINT daily_report_key IF NOT EXISTS
FOR (d:DailyReport) REQUIRE (d.wellcode, d.date) IS UNIQUE;

CREATE CONSTRAINT bit_type_code IF NOT EXISTS
FOR (t:BitType) REQUIRE t.code IS UNIQUE;

CREATE CONSTRAINT operation_block_id IF NOT EXISTS
FOR (o:OperationBlock) REQUIRE o.id IS UNIQUE;

CREATE CONSTRAINT event_candidate_id IF NOT EXISTS
FOR (e:EventCandidate) REQUIRE e.id IS UNIQUE;

CREATE CONSTRAINT formation_source_key IF NOT EXISTS
FOR (f:Formation) REQUIRE (f.source_system, f.source_key) IS UNIQUE;

CREATE INDEX daily_report_operation_parse_status IF NOT EXISTS
FOR (d:DailyReport) ON (d.operation_parse_status);
"""

VECTOR_INDEX_CYPHER = """
CREATE VECTOR INDEX dailyReportEmbeddings IF NOT EXISTS
FOR (d:DailyReport)
ON d.embedding
OPTIONS {
    indexConfig: {
        `vector.dimensions`: 384,
        `vector.similarity_function`: 'cosine'
    }
};
"""
