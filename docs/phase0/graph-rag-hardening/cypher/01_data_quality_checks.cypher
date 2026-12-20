// OIL AI Phase 0 graph data-quality spot checks.
// The authoritative/full gate is:
//   python scripts/graph_data_quality.py --fail-on-errors
// Pass the exact graph_rag.wellcodes.INVALID_WELLCODE_CYPHER_RE value:
// :param invalidWellcodeRegex => '(?i)^\s*(?:\(?\s*\d+\s+row(?:s|\(s\))?\s+affected\s*\)?|completion\s+time\s*:.*|(?:command(?:s|\(s\))?|quer(?:y|ies)|batch(?:es)?)\s+(?:completed|executed|finished)(?:\s+successfully)?[.!]?|(?:execution|elapsed)\s+time\s*:.*|sql\s+server\s+(?:parse\s+and\s+compile\s+time|execution\s+times?)\s*:?.*|changed\s+database\s+context\s+to\s+.*|msg\s+\d+\s*,\s*level\s+\d+.*)\s*$';

// Invalid Well nodes not safely excluded: must be zero.
MATCH (w:Well)
WHERE (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalidWellcodeRegex)
  AND coalesce(w.excluded_from_crosswalk, false) = false
RETURN count(w) AS count, collect({wellcode: w.wellcode})[..20] AS samples;

// Invalid Well nodes safely retained for audit: informational.
MATCH (w:Well)
WHERE (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalidWellcodeRegex)
  AND coalesce(w.excluded_from_crosswalk, false) = true
RETURN count(w) AS count,
       collect({wellcode: w.wellcode, reason: w.exclusion_reason})[..20] AS samples;

// Case-only report mismatches after migration: must be zero.
MATCH (d:DailyReport)
WHERE NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
MATCH (w:Well)
WHERE toUpper(trim(w.wellcode)) = toUpper(trim(d.wellcode))
  AND coalesce(w.excluded_from_crosswalk, false) = false
RETURN count(d) AS count,
       collect({wellcode: d.wellcode, canonical: w.wellcode, date: toString(d.date)})[..20] AS samples;

// Export-eligible reports without an exact Well: must be zero.
MATCH (d:DailyReport)
WHERE coalesce(d.excluded_from_crosswalk, false) = false
  AND NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
RETURN count(d) AS count,
       collect({wellcode: d.wellcode, date: toString(d.date)})[..20] AS samples;

// Known unresolved source evidence: informational.
MATCH (d:DailyReport {well_resolution_status: 'unresolved'})
WHERE coalesce(d.excluded_from_crosswalk, false) = true
RETURN count(d) AS count,
       collect({wellcode: d.wellcode, date: toString(d.date), reason: d.resolution_reason})[..20] AS samples;

// Reports still awaiting the current parser: must be zero.
MATCH (d:DailyReport)
WHERE d.dailyReport IS NOT NULL AND trim(d.dailyReport) <> ''
  AND (d.operation_parser_version <> 'operation_blocks_v2'
       OR NOT d.operation_parse_status IN ['parsed', 'skipped_no_blocks'])
RETURN count(d) AS count,
       collect({wellcode: d.wellcode, date: toString(d.date), status: d.operation_parse_status})[..20] AS samples;

// Candidate contract/source evidence violations: must be zero.
MATCH (e:EventCandidate)
WHERE e.is_candidate <> true OR e.canonical_status <> 'candidate'
   OR e.source_text IS NULL OR e.confidence IS NULL OR e.matched_rules IS NULL
   OR NOT EXISTS { MATCH (e)-[:EVIDENCED_BY]->(:OperationBlock) }
RETURN count(e) AS count, collect({id: e.id, wellcode: e.wellcode})[..20] AS samples;

// Phase 0 must not promote parser candidates to Event: must be zero.
MATCH (e:Event)
WHERE e.is_candidate = true OR e.parser_version IS NOT NULL OR e.canonical_status = 'candidate'
RETURN count(e) AS count, collect({element_id: elementId(e), id: e.id})[..20] AS samples;
