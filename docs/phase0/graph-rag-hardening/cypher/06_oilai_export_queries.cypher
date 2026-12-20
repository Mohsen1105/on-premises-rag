// OIL AI Phase 0 read/export examples. The API implementation is
// graph_rag/oilai_read.py. These queries expose evidence only, require an exact
// valid/non-excluded Well path, and never promote EventCandidate to Event.
//
// :param wellcode => 'AB-402WO1';
// :param dateFrom => null;
// :param dateTo => null;
// :param q => null;
// :param invalidWellcodeRegex => '<graph_rag.wellcodes.INVALID_WELLCODE_CYPHER_RE>';

// 1. Wells.
MATCH (w:Well)
WHERE w.wellcode IS NOT NULL AND trim(w.wellcode) <> ''
  AND NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND ($wellcode IS NULL OR w.wellcode = $wellcode)
OPTIONAL MATCH (w)-[:HAS_DAILY_REPORT]->(d:DailyReport)
RETURN w.wellcode AS wellcode,
       w.wellcode AS source_text, w.wellcode AS evidence_text,
       w.rig AS rig, w.contractor AS contractor, w.area AS area, w.location AS location,
       count(d) AS report_count, min(d.date) AS first_report_date, max(d.date) AS last_report_date,
       w.source_system AS source_system, w.source_table AS source_table,
       w.source_object AS source_object, w.source_key AS source_key,
       w.source_wellcode AS source_wellcode, w.load_batch_id AS load_batch_id,
       w.loaded_at AS loaded_at, w.provenance_status AS provenance_status
ORDER BY wellcode LIMIT 200;

// 2. Daily reports (original fields preserved).
MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
WHERE w.wellcode = d.wellcode
  AND NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND coalesce(d.excluded_from_crosswalk, false) = false
  AND ($wellcode IS NULL OR d.wellcode = $wellcode)
  AND ($dateFrom IS NULL OR d.date >= date($dateFrom))
  AND ($dateTo IS NULL OR d.date <= date($dateTo))
RETURN d.wellcode AS wellcode, d.date AS date,
       d.summary AS summary, d.dailyReport AS daily_report,
       d.dailyReport AS source_text, d.dailyReport AS evidence_text,
       d.summary AS summary_evidence_text,
       d.source_system AS source_system, d.source_table AS source_table,
       d.source_object AS source_object, d.source_key AS source_key,
       d.source_wellcode AS source_wellcode, d.source_date AS source_date,
       d.source_calendar AS source_calendar, d.date_quality_status AS date_quality_status,
       d.load_batch_id AS load_batch_id, d.loaded_at AS loaded_at,
       d.provenance_status AS provenance_status
ORDER BY wellcode, date LIMIT 200;

// 3. Formation/lithology facts.
MATCH (f:Formation)-[:PENETRATED_IN]->(w:Well)
WHERE NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND ($wellcode IS NULL OR w.wellcode = $wellcode)
  AND ($dateFrom IS NULL OR f.date >= date($dateFrom))
  AND ($dateTo IS NULL OR f.date <= date($dateTo))
RETURN w.wellcode AS wellcode, f.date AS date,
       coalesce(f.source_text,
                coalesce(f.formationName, f.formationCode, '') +
                CASE WHEN f.lithology IS NULL THEN '' ELSE ' | ' + f.lithology END +
                CASE WHEN f.depthPoint IS NULL THEN '' ELSE ' @ ' + toString(f.depthPoint) END) AS evidence_text,
       f.recordId AS record_id, f.formation_source_id AS formation_source_id,
       f.formationCode AS formation_code, f.formationName AS formation_name,
       f.lithology_source_id AS lithology_source_id, f.lithology AS lithology,
       f.source_depth_value AS source_depth_value, f.depth_unit AS depth_unit,
       f.depth_datum AS depth_datum,
       f.source_system AS source_system, f.source_table AS source_table,
       f.source_object AS source_object, f.source_key AS source_key,
       f.source_wellcode AS source_wellcode, f.source_date AS source_date,
       f.source_calendar AS source_calendar, f.date_quality_status AS date_quality_status,
       f.load_batch_id AS load_batch_id, f.loaded_at AS loaded_at,
       f.provenance_status AS provenance_status
ORDER BY wellcode, date, source_depth_value LIMIT 200;

// 4. Parsed operation blocks.
MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_OPERATION_BLOCK]->(op:OperationBlock)
WHERE w.wellcode = d.wellcode AND d.wellcode = op.wellcode
  AND NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND coalesce(d.excluded_from_crosswalk, false) = false
  AND ($wellcode IS NULL OR op.wellcode = $wellcode)
  AND ($dateFrom IS NULL OR op.date >= date($dateFrom))
  AND ($dateTo IS NULL OR op.date <= date($dateTo))
  AND ($q IS NULL OR toLower(op.source_text) CONTAINS toLower($q))
RETURN op.id AS id, op.wellcode AS wellcode, op.date AS date,
       op.block_index AS block_index, op.block_order AS block_order,
       op.activity_path AS activity_path, op.description AS description,
       op.source_text AS source_text, op.evidence_text AS evidence_text,
       op.confidence AS confidence, op.parser_version AS parser_version,
       op.source_system AS source_system, op.source_table AS source_table,
       op.source_object AS source_object, op.source_key AS source_key,
       op.source_wellcode AS source_wellcode, op.source_date AS source_date,
       op.source_calendar AS source_calendar, op.date_quality_status AS date_quality_status,
       op.load_batch_id AS load_batch_id, op.loaded_at AS loaded_at,
       op.provenance_status AS provenance_status
ORDER BY wellcode, date, block_index LIMIT 200;

// 5. Non-canonical event candidates.
MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_EVENT_CANDIDATE]->(e:EventCandidate)
MATCH (e)-[:EVIDENCED_BY]->(op:OperationBlock)
WHERE w.wellcode = d.wellcode AND d.wellcode = e.wellcode
  AND NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND coalesce(d.excluded_from_crosswalk, false) = false
  AND e.is_candidate = true AND e.canonical_status = 'candidate'
  AND ($wellcode IS NULL OR e.wellcode = $wellcode)
  AND ($dateFrom IS NULL OR e.date >= date($dateFrom))
  AND ($dateTo IS NULL OR e.date <= date($dateTo))
RETURN e.id AS id, e.wellcode AS wellcode, e.date AS date,
       e.event_family_candidate AS event_family_candidate,
       e.event_type_candidate AS event_type_candidate,
       e.confidence AS confidence, e.matched_terms AS matched_terms,
       e.matched_rules AS matched_rules, e.rule_version AS rule_version,
       e.source_text AS source_text, e.evidence_text AS evidence_text,
       e.is_candidate AS is_candidate, e.canonical_status AS canonical_status,
       op.id AS operation_block_id, op.activity_path AS activity_path,
       e.source_system AS source_system, e.source_table AS source_table,
       e.source_object AS source_object, e.source_key AS source_key,
       e.source_wellcode AS source_wellcode, e.source_date AS source_date,
       e.source_calendar AS source_calendar, e.date_quality_status AS date_quality_status,
       e.load_batch_id AS load_batch_id, e.loaded_at AS loaded_at,
       e.provenance_status AS provenance_status, e.parser_version AS parser_version
ORDER BY wellcode, date, confidence DESC LIMIT 200;

// 6. Embedded summary knowledge evidence.
MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
WHERE w.wellcode = d.wellcode
  AND NOT w.wellcode =~ $invalidWellcodeRegex
  AND coalesce(w.excluded_from_crosswalk, false) = false
  AND coalesce(d.excluded_from_crosswalk, false) = false
  AND d.summary IS NOT NULL AND trim(d.summary) <> ''
  AND ($wellcode IS NULL OR d.wellcode = $wellcode)
  AND ($dateFrom IS NULL OR d.date >= date($dateFrom))
  AND ($dateTo IS NULL OR d.date <= date($dateTo))
  AND ($q IS NULL OR toLower(d.summary) CONTAINS toLower($q))
RETURN d.wellcode AS wellcode, d.date AS date,
       'daily_report_summary' AS evidence_kind,
       d.summary AS source_text, d.summary AS evidence_text,
       d.embedding IS NOT NULL AS has_embedding, size(d.summary) AS summary_length,
       d.source_system AS source_system, d.source_table AS source_table,
       d.source_object AS source_object, d.source_key AS source_key,
       d.source_wellcode AS source_wellcode, d.source_date AS source_date,
       d.source_calendar AS source_calendar, d.date_quality_status AS date_quality_status,
       d.load_batch_id AS load_batch_id, d.loaded_at AS loaded_at,
       d.provenance_status AS provenance_status
ORDER BY wellcode, date LIMIT 200;
