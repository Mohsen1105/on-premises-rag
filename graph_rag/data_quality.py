"""Phase 0 graph-quality validation with bounded fast and offline audit modes.

``fast`` is the default acceptance gate.  It uses indexed or bounded probes and
checks the production Phase 0 invariants without walking every evidence node.

``offline`` is intentionally exhaustive.  It reads millions of nodes and
relationships (including 4.5M OperationBlocks), so run it during a low-traffic
window with the Docker Neo4j allocation available (4 GiB page cache, 4–8 GiB
heap, 8 GiB transaction maximum, 16 GiB container limit in docker-compose).
The previous live run took 205–261 seconds before the Docker restart exposed a
defunct Bolt connection.  Use a generous explicit deadline and per-check
timeout; do not use offline mode as an API health probe.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Callable, Mapping, Sequence

from neo4j import Query

from graph_rag.neo4j_client import close_driver, get_driver
from graph_rag.operation_extraction import PARSER_VERSION
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE

# Backward-compatible name used by older callers; now covers all console noise.
SQL_NOISE_CYPHER_RE = INVALID_WELLCODE_CYPHER_RE

FAST_MODE = "fast"
OFFLINE_MODE = "offline"
VALIDATION_MODES = frozenset({FAST_MODE, OFFLINE_MODE})

FAST_DEFAULTS: dict[str, Any] = {
    "expected_total_wells": 6308,
    "expected_valid_wells": 6306,
    "expected_excluded_bogus_wells": 2,
    "expected_unresolved_reports": 85,
    "unresolved_wellcodes": ["AM-001EXP", "AN-001EXP"],
    "well_sample_limit": 64,
    "daily_report_sample_limit": 5000,
    "provenance_sample_limit": 250,
    "candidate_sample_limit": 250,
}


@dataclass(frozen=True)
class QualityCheck:
    name: str
    cypher: str
    severity: str = "error"
    expect_zero: bool = True
    description: str = ""


# Exhaustive offline audit.  It remains separate from the acceptance gate so
# operators can make an explicit resource-window decision.
QUALITY_CHECKS: tuple[QualityCheck, ...] = (
    QualityCheck(
        "no_bogus_wellcodes",
        """
        MATCH (w:Well)
        WHERE (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalid_regex)
          AND coalesce(w.excluded_from_crosswalk, false) = false
        RETURN count(w) AS count,
               collect({wellcode: w.wellcode, labels: labels(w)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "excluded_bogus_wellcodes",
        """
        MATCH (w:Well)
        WHERE (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalid_regex)
          AND coalesce(w.excluded_from_crosswalk, false) = true
        RETURN count(w) AS count,
               collect({wellcode: w.wellcode, reason: w.exclusion_reason})[..$sample_limit] AS samples
        """,
        severity="info",
        expect_zero=False,
    ),
    QualityCheck(
        "unique_well_wellcode",
        """
        MATCH (w:Well)
        WHERE w.wellcode IS NOT NULL
        WITH w.wellcode AS wellcode, count(w) AS c
        WHERE c > 1
        RETURN count(*) AS count,
               collect({wellcode: wellcode, count: c})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "daily_reports_have_valid_wellcode",
        """
        MATCH (d:DailyReport)
        WHERE d.wellcode IS NULL OR trim(d.wellcode) = '' OR d.wellcode =~ $invalid_regex
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "daily_report_source_evidence_present",
        """
        MATCH (d:DailyReport)
        WHERE d.dailyReport IS NULL OR trim(d.dailyReport) = ''
           OR d.summary IS NULL OR trim(d.summary) = ''
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "daily_report_case_mismatches",
        """
        MATCH (d:DailyReport)
        WHERE NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
        MATCH (w:Well)
        WHERE toUpper(trim(w.wellcode)) = toUpper(trim(d.wellcode))
          AND coalesce(w.excluded_from_crosswalk, false) = false
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, canonical: w.wellcode, date: toString(d.date)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "daily_reports_link_to_matching_well",
        """
        MATCH (d:DailyReport)
        WHERE coalesce(d.excluded_from_crosswalk, false) = false
        MATCH (w:Well {wellcode: d.wellcode})
        WHERE coalesce(w.excluded_from_crosswalk, false) = false
          AND NOT (w)-[:HAS_DAILY_REPORT]->(d)
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "daily_reports_without_matching_well",
        """
        MATCH (d:DailyReport)
        WHERE d.wellcode IS NOT NULL
          AND trim(d.wellcode) <> ''
          AND NOT d.wellcode =~ $invalid_regex
          AND coalesce(d.excluded_from_crosswalk, false) = false
          AND NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date)})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "unresolved_daily_reports",
        """
        MATCH (d:DailyReport)
        WHERE d.well_resolution_status = 'unresolved'
          AND coalesce(d.excluded_from_crosswalk, false) = true
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date), reason: d.resolution_reason})[..$sample_limit] AS samples
        """,
        severity="info",
        expect_zero=False,
    ),
    QualityCheck(
        "provenance_required_fields",
        """
        CALL {
          MATCH (n:Well)
          WHERE coalesce(n.excluded_from_crosswalk, false) = false
            AND (n.source_system IS NULL OR (n.source_table IS NULL AND n.source_object IS NULL)
                 OR n.load_batch_id IS NULL OR n.loaded_at IS NULL OR n.provenance_status IS NULL)
          RETURN count(n) AS c
          UNION ALL
          MATCH (n:DailyReport)
          WHERE n.source_system IS NULL OR (n.source_table IS NULL AND n.source_object IS NULL)
             OR n.load_batch_id IS NULL OR n.loaded_at IS NULL OR n.provenance_status IS NULL
             OR n.date_quality_status IS NULL
          RETURN count(n) AS c
          UNION ALL
          MATCH (n:Formation)
          WHERE n.source_system IS NULL OR (n.source_table IS NULL AND n.source_object IS NULL)
             OR n.load_batch_id IS NULL OR n.loaded_at IS NULL OR n.provenance_status IS NULL
             OR n.date_quality_status IS NULL
          RETURN count(n) AS c
          UNION ALL
          MATCH (n:OperationBlock)
          WHERE n.source_system IS NULL OR (n.source_table IS NULL AND n.source_object IS NULL)
             OR n.load_batch_id IS NULL OR n.loaded_at IS NULL OR n.provenance_status IS NULL
             OR n.date_quality_status IS NULL
          RETURN count(n) AS c
          UNION ALL
          MATCH (n:EventCandidate)
          WHERE n.source_system IS NULL OR (n.source_table IS NULL AND n.source_object IS NULL)
             OR n.load_batch_id IS NULL OR n.loaded_at IS NULL OR n.provenance_status IS NULL
             OR n.date_quality_status IS NULL
          RETURN count(n) AS c
        }
        RETURN sum(c) AS count, [] AS samples
        """,
        description="Offline label-scoped completeness scan; avoids an all-node scan.",
    ),
    QualityCheck(
        "complete_provenance_has_source_key",
        """
        CALL {
          MATCH (n:Well) WHERE n.provenance_status IN ['source_complete','source_derived'] AND n.source_key IS NULL RETURN count(n) AS c
          UNION ALL MATCH (n:DailyReport) WHERE n.provenance_status IN ['source_complete','source_derived'] AND n.source_key IS NULL RETURN count(n) AS c
          UNION ALL MATCH (n:Formation) WHERE n.provenance_status IN ['source_complete','source_derived'] AND n.source_key IS NULL RETURN count(n) AS c
          UNION ALL MATCH (n:OperationBlock) WHERE n.provenance_status IN ['source_complete','source_derived'] AND n.source_key IS NULL RETURN count(n) AS c
          UNION ALL MATCH (n:EventCandidate) WHERE n.provenance_status IN ['source_complete','source_derived'] AND n.source_key IS NULL RETURN count(n) AS c
        }
        RETURN sum(c) AS count, [] AS samples
        """,
        description="Offline label-scoped lineage scan; no property index is selective for this null/OR predicate.",
    ),
    QualityCheck(
        "operation_blocks_present_when_reports_support_them",
        """
        CALL { MATCH (d:DailyReport) WHERE d.dailyReport IS NOT NULL AND trim(d.dailyReport) <> '' RETURN count(d) AS reports }
        CALL { MATCH (op:OperationBlock) RETURN count(op) AS blocks }
        RETURN CASE WHEN reports > 0 AND blocks = 0 THEN 1 ELSE 0 END AS count,
               [{source_reports: reports, operation_blocks: blocks}] AS samples
        """,
    ),
    QualityCheck(
        "daily_report_operation_backfill_complete",
        """
        MATCH (d:DailyReport)
        WHERE d.dailyReport IS NOT NULL
          AND trim(d.dailyReport) <> ''
          AND (d.operation_parser_version IS NULL OR d.operation_parser_version <> $parser_version
               OR NOT d.operation_parse_status IN ['parsed','skipped_no_blocks'])
        RETURN count(d) AS count,
               collect({wellcode: d.wellcode, date: toString(d.date), status: d.operation_parse_status})[..$sample_limit] AS samples
        """,
    ),
    QualityCheck(
        "event_candidates_present_when_reports_support_them",
        """
        CALL {
          MATCH (d:DailyReport)
          WHERE toUpper(d.dailyReport) =~ '.*(STUCK|LOSS|FAILURE|REPAIR|WAITING|DELAY|FISHING|TIGHT HOLE|HIGH TORQUE).*'
          RETURN count(d) AS supporting_reports
        }
        CALL { MATCH (e:EventCandidate {is_candidate: true, canonical_status: 'candidate'}) RETURN count(e) AS candidates }
        RETURN CASE WHEN supporting_reports > 0 AND candidates = 0 THEN 1 ELSE 0 END AS count,
               [{supporting_reports: supporting_reports, event_candidates: candidates}] AS samples
        """,
    ),
    QualityCheck(
        "export_eligible_operation_blocks_have_report_and_well_links",
        """
        CALL {
          MATCH (op:OperationBlock)
          WHERE NOT EXISTS { MATCH (:DailyReport)-[:HAS_OPERATION_BLOCK]->(op) }
          RETURN count(op) AS orphan_blocks
        }
        CALL {
          MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_OPERATION_BLOCK]->(op:OperationBlock)
          WHERE coalesce(w.excluded_from_crosswalk, false) = false
            AND coalesce(d.excluded_from_crosswalk, false) = false
            AND NOT w.wellcode =~ $invalid_regex
            AND (w.wellcode <> d.wellcode OR d.wellcode <> op.wellcode OR NOT (op)-[:ON_WELL]->(w))
          RETURN count(op) AS invalid_link_blocks
        }
        RETURN orphan_blocks + invalid_link_blocks AS count, [] AS samples
        """,
        description="Offline relationship expansion over export-eligible evidence; run only in a maintenance window.",
    ),
    QualityCheck(
        "event_candidates_are_source_backed",
        """
        CALL {
          MATCH (e:EventCandidate)
          WHERE e.is_candidate <> true OR e.canonical_status <> 'candidate' OR e.source_text IS NULL
             OR e.confidence IS NULL OR e.matched_rules IS NULL
             OR NOT EXISTS { MATCH (e)-[:EVIDENCED_BY]->(:OperationBlock) }
             OR NOT EXISTS { MATCH (:DailyReport)-[:HAS_EVENT_CANDIDATE]->(e) }
          RETURN count(e) AS contract_violations
        }
        CALL {
          MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_EVENT_CANDIDATE]->(e:EventCandidate)
          WHERE coalesce(w.excluded_from_crosswalk, false) = false
            AND coalesce(d.excluded_from_crosswalk, false) = false
            AND NOT w.wellcode =~ $invalid_regex
            AND (w.wellcode <> d.wellcode OR d.wellcode <> e.wellcode OR NOT (e)-[:ON_WELL]->(w))
          RETURN count(e) AS invalid_link_candidates
        }
        RETURN contract_violations + invalid_link_candidates AS count, [] AS samples
        """,
        description="Offline relationship expansion over candidate evidence; run only in a maintenance window.",
    ),
    QualityCheck(
        "no_candidate_promoted_to_canonical_event",
        """
        MATCH (e:Event)
        WHERE e.is_candidate = true OR e.parser_version IS NOT NULL OR e.canonical_status = 'candidate'
        RETURN count(e) AS count,
               collect({element_id: elementId(e), id: e.id})[..$sample_limit] AS samples
        """,
    ),
)


# Fast acceptance gate. Every query is bounded by a small label/index probe or
# by a deterministic known Phase 0 invariant. It is intentionally not a full
# proof of all evidence relationships; that remains the offline audit.
FAST_ACCEPTANCE_CHECKS: tuple[QualityCheck, ...] = (
    QualityCheck(
        "fast_well_inventory",
        """
        MATCH (w:Well)
        WITH count(w) AS total_wells,
             count(CASE WHEN NOT coalesce(w.excluded_from_crosswalk, false)
                               AND w.wellcode IS NOT NULL AND trim(w.wellcode) <> ''
                               AND NOT w.wellcode =~ $invalid_regex THEN 1 END) AS valid_wells,
             count(CASE WHEN coalesce(w.excluded_from_crosswalk, false)
                               AND (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalid_regex)
                        THEN 1 END) AS excluded_bogus_wells,
             count(CASE WHEN NOT coalesce(w.excluded_from_crosswalk, false)
                               AND (w.wellcode IS NULL OR trim(w.wellcode) = '' OR w.wellcode =~ $invalid_regex)
                        THEN 1 END) AS unexcluded_bogus_wells
        RETURN CASE WHEN total_wells = $expected_total_wells
                          AND valid_wells = $expected_valid_wells
                          AND excluded_bogus_wells = $expected_excluded_bogus_wells
                          AND unexcluded_bogus_wells = 0
                    THEN 0 ELSE 1 END AS count,
               [{total_wells: total_wells, valid_wells: valid_wells,
                 excluded_bogus_wells: excluded_bogus_wells,
                 unexcluded_bogus_wells: unexcluded_bogus_wells}] AS samples,
               {total_wells: total_wells, valid_wells: valid_wells,
                excluded_bogus_wells: excluded_bogus_wells,
                unexcluded_bogus_wells: unexcluded_bogus_wells} AS metrics
        """,
        description="Exact small Well inventory and exclusion invariant.",
    ),
    QualityCheck(
        "fast_wellcode_constraint_present",
        """
        SHOW CONSTRAINTS YIELD name, type, labelsOrTypes, properties
        WHERE name = 'well_unique' AND type = 'UNIQUENESS'
          AND labelsOrTypes = ['Well'] AND properties = ['wellcode']
        RETURN CASE WHEN count(*) = 1 THEN 0 ELSE 1 END AS count,
               [{matching_constraints: count(*)}] AS samples,
               {matching_constraints: count(*)} AS metrics
        """,
        description="Confirms schema-enforced Well identity uniqueness without a graph scan.",
    ),
    QualityCheck(
        "fast_wellcode_duplicates",
        """
        MATCH (w:Well)
        WHERE w.wellcode IS NOT NULL
        WITH w.wellcode AS wellcode, count(w) AS duplicates
        WHERE duplicates > 1
        RETURN count(*) AS count,
               collect({wellcode: wellcode, count: duplicates})[..$sample_limit] AS samples,
               {duplicates: count(*)} AS metrics
        """,
        description="Small indexed Well duplicate verification.",
    ),
    QualityCheck(
        "fast_daily_report_link_sample",
        """
        MATCH (w:Well)
        WHERE w.wellcode IS NOT NULL AND trim(w.wellcode) <> ''
          AND NOT w.wellcode =~ $invalid_regex
          AND coalesce(w.excluded_from_crosswalk, false) = false
        WITH w ORDER BY w.wellcode LIMIT $well_sample_limit
        MATCH (w)-[:HAS_DAILY_REPORT]->(d:DailyReport)
        WITH w, d LIMIT $daily_report_sample_limit
        WITH count(d) AS inspected,
             count(CASE WHEN d.wellcode IS NULL OR d.wellcode <> w.wellcode
                               OR trim(d.wellcode) = '' OR d.wellcode =~ $invalid_regex
                               OR coalesce(d.excluded_from_crosswalk, false) = true THEN 1 END) AS violations
        RETURN CASE WHEN inspected = 0 OR violations > 0 THEN 1 ELSE 0 END AS count,
               [{inspected_reports: inspected, violations: violations}] AS samples,
               {inspected_reports: inspected, violations: violations} AS metrics
        """,
        description="Deterministic bounded sample of exact Well-to-DailyReport paths.",
    ),
    QualityCheck(
        "fast_unresolved_reports_excluded",
        """
        MATCH (d:DailyReport)
        WHERE d.wellcode IN $unresolved_wellcodes
        WITH count(d) AS known_code_reports,
             count(CASE WHEN d.well_resolution_status = 'unresolved'
                               AND coalesce(d.excluded_from_crosswalk, false) = true THEN 1 END) AS correctly_excluded
        RETURN CASE WHEN known_code_reports = $expected_unresolved_reports
                          AND correctly_excluded = $expected_unresolved_reports THEN 0 ELSE 1 END AS count,
               [{known_code_reports: known_code_reports, correctly_excluded: correctly_excluded,
                 expected_unresolved_reports: $expected_unresolved_reports}] AS samples,
               {known_code_reports: known_code_reports, correctly_excluded: correctly_excluded} AS metrics
        """,
        description="Exact indexed check for AM-001EXP and AN-001EXP Phase 0 exclusions.",
    ),
    QualityCheck(
        "fast_provenance_status_sample",
        """
        CALL {
          MATCH (n:Well) WHERE coalesce(n.excluded_from_crosswalk, false) = false
          WITH n LIMIT $provenance_sample_limit
          RETURN 'Well' AS label, count(n) AS inspected,
                 count(CASE WHEN n.provenance_status IS NULL OR n.source_system IS NULL
                                  OR n.source_object IS NULL OR n.source_wellcode IS NULL
                                  OR n.load_batch_id IS NULL OR n.loaded_at IS NULL THEN 1 END) AS violations
          UNION ALL
          MATCH (n:DailyReport) WITH n LIMIT $provenance_sample_limit
          RETURN 'DailyReport' AS label, count(n) AS inspected,
                 count(CASE WHEN n.provenance_status IS NULL OR n.source_system IS NULL
                                  OR n.source_object IS NULL OR n.source_wellcode IS NULL
                                  OR n.load_batch_id IS NULL OR n.loaded_at IS NULL
                                  OR n.source_calendar IS NULL OR n.date_quality_status IS NULL THEN 1 END) AS violations
          UNION ALL
          MATCH (n:Formation) WITH n LIMIT $provenance_sample_limit
          RETURN 'Formation' AS label, count(n) AS inspected,
                 count(CASE WHEN n.provenance_status IS NULL OR n.source_system IS NULL
                                  OR n.source_object IS NULL OR n.source_wellcode IS NULL
                                  OR n.load_batch_id IS NULL OR n.loaded_at IS NULL
                                  OR n.source_calendar IS NULL OR n.date_quality_status IS NULL THEN 1 END) AS violations
          UNION ALL
          MATCH (n:OperationBlock) WITH n LIMIT $provenance_sample_limit
          RETURN 'OperationBlock' AS label, count(n) AS inspected,
                 count(CASE WHEN n.provenance_status IS NULL OR n.source_system IS NULL
                                  OR n.source_object IS NULL OR n.source_wellcode IS NULL
                                  OR n.load_batch_id IS NULL OR n.loaded_at IS NULL
                                  OR n.source_calendar IS NULL OR n.date_quality_status IS NULL THEN 1 END) AS violations
          UNION ALL
          MATCH (n:EventCandidate) WITH n LIMIT $provenance_sample_limit
          RETURN 'EventCandidate' AS label, count(n) AS inspected,
                 count(CASE WHEN n.provenance_status IS NULL OR n.source_system IS NULL
                                  OR n.source_object IS NULL OR n.source_wellcode IS NULL
                                  OR n.load_batch_id IS NULL OR n.loaded_at IS NULL
                                  OR n.source_calendar IS NULL OR n.date_quality_status IS NULL THEN 1 END) AS violations
        }
        WITH collect({label: label, inspected: inspected, violations: violations}) AS per_label,
             sum(violations) AS violations
        RETURN CASE WHEN violations = 0 THEN 0 ELSE violations END AS count,
               per_label AS samples, {per_label: per_label, violations: violations} AS metrics
        """,
        description="Bounded provenance consistency probes across every target label.",
    ),
    QualityCheck(
        "fast_source_backed_candidate_sample",
        """
        MATCH (e:EventCandidate)
        WHERE e.id IS NOT NULL
        WITH e ORDER BY e.id LIMIT $candidate_sample_limit
        WITH count(e) AS inspected,
             count(CASE WHEN e.is_candidate <> true OR e.canonical_status <> 'candidate'
                               OR e.source_text IS NULL OR e.confidence IS NULL OR e.matched_rules IS NULL
                               OR NOT EXISTS { MATCH (e)-[:EVIDENCED_BY]->(:OperationBlock) }
                               OR NOT EXISTS { MATCH (:DailyReport)-[:HAS_EVENT_CANDIDATE]->(e) }
                          THEN 1 END) AS violations
        RETURN CASE WHEN inspected = 0 OR violations > 0 THEN 1 ELSE 0 END AS count,
               [{inspected_candidates: inspected, violations: violations}] AS samples,
               {inspected_candidates: inspected, violations: violations} AS metrics
        """,
        description="Bounded candidate contract and evidence-link probe using EventCandidate.id.",
    ),
    QualityCheck(
        "fast_no_candidate_promoted_to_canonical_event",
        """
        MATCH (e:Event)
        WHERE e.is_candidate = true OR e.parser_version IS NOT NULL OR e.canonical_status = 'candidate'
        RETURN count(e) AS count,
               collect({element_id: elementId(e), id: e.id})[..$sample_limit] AS samples,
               {canonical_candidate_events: count(e)} AS metrics
        """,
        description="Exact canonical-boundary check; no EventCandidate may be promoted in Phase 0.",
    ),
)


@dataclass(frozen=True)
class ValidationReport:
    mode: str
    started_at: str
    finished_at: str
    duration_ms: int
    neo4j: dict[str, Any]
    check_timeout_seconds: float | None
    deadline_seconds: float | None
    stop_on_error: bool
    checks: list[dict[str, Any]]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_quality_checks(mode: str) -> tuple[QualityCheck, ...]:
    if mode == FAST_MODE:
        return FAST_ACCEPTANCE_CHECKS
    if mode == OFFLINE_MODE:
        return QUALITY_CHECKS
    raise ValueError(f"Unsupported validation mode {mode!r}; expected one of {sorted(VALIDATION_MODES)}")


def _error_state(exc: Exception) -> str:
    text = f"{getattr(exc, 'code', '')} {exc}".lower()
    return "timeout" if "timeout" in text or "timed out" in text else "error"


def _close_failed_driver() -> None:
    try:
        close_driver()
    except Exception:
        # A failed/disconnected driver must never hide the original check result.
        pass


def get_neo4j_info(timeout_seconds: float | None = 5.0) -> dict[str, Any]:
    """Read server identity independently so a failed check preserves it when possible."""
    session = None
    try:
        session = get_driver().session()
        row = session.run(
            Query(
                "CALL dbms.components() YIELD name, versions, edition "
                "RETURN name, versions, edition LIMIT 1",
                timeout=timeout_seconds,
            )
        ).single()
        if not row:
            return {"status": "error", "error": "dbms.components returned no row"}
        return {
            "status": "ok",
            "name": row.get("name"),
            "version": (row.get("versions") or [None])[0],
            "edition": row.get("edition"),
        }
    except Exception as exc:
        _close_failed_driver()
        return {
            "status": _error_state(exc),
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def _deadline_result(check: QualityCheck, mode: str, neo4j_version: str | None) -> dict[str, Any]:
    timestamp = _utcnow()
    return {
        "name": check.name,
        "mode": mode,
        "severity": check.severity,
        "status": "timeout",
        "state": "overall_deadline_exceeded",
        "count": None,
        "samples": [],
        "metrics": {},
        "started_at": timestamp,
        "finished_at": timestamp,
        "duration_ms": 0,
        "timeout_seconds": 0,
        "neo4j_version": neo4j_version,
        "error_type": "OverallDeadlineExceeded",
        "error": "Overall validation deadline elapsed before this check started.",
    }


def _run_one_check(
    check: QualityCheck,
    *,
    mode: str,
    params: Mapping[str, Any],
    timeout_seconds: float | None,
    neo4j_version: str | None,
) -> dict[str, Any]:
    started_at = _utcnow()
    started = perf_counter()
    session = None
    try:
        session = get_driver().session()
        query = Query(check.cypher, timeout=timeout_seconds) if timeout_seconds else check.cypher
        row = session.run(query, **params).single()
        count = int(row["count"]) if row and row.get("count") is not None else 0
        status = "observed" if not check.expect_zero else ("pass" if count == 0 else "fail")
        return {
            "name": check.name,
            "mode": mode,
            "severity": check.severity,
            "status": status,
            "state": "completed",
            "count": count,
            "samples": row.get("samples") if row else [],
            "metrics": row.get("metrics") if row and row.get("metrics") is not None else {},
            "started_at": started_at,
            "finished_at": _utcnow(),
            "duration_ms": round((perf_counter() - started) * 1000),
            "timeout_seconds": timeout_seconds,
            "neo4j_version": neo4j_version,
            "error_type": None,
            "error": None,
        }
    except Exception as exc:
        state = _error_state(exc)
        _close_failed_driver()
        return {
            "name": check.name,
            "mode": mode,
            "severity": check.severity,
            "status": state,
            "state": "query_failed",
            "count": None,
            "samples": [],
            "metrics": {},
            "started_at": started_at,
            "finished_at": _utcnow(),
            "duration_ms": round((perf_counter() - started) * 1000),
            "timeout_seconds": timeout_seconds,
            "neo4j_version": neo4j_version,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def run_quality_validation(
    *,
    mode: str = FAST_MODE,
    sample_limit: int = 20,
    check_timeout_seconds: float | None = None,
    deadline_seconds: float | None = None,
    stop_on_error: bool = False,
    expectations: Mapping[str, Any] | None = None,
    progress: Callable[[str, dict[str, Any]], None] | None = None,
    checks: Sequence[QualityCheck] | None = None,
) -> ValidationReport:
    """Run isolated read-only checks and retain completed results after failures.

    A fresh Bolt session is opened and closed for every check. A timeout or
    connection loss therefore cannot poison later checks; the cached driver is
    closed after a failed session so the next check reconnects cleanly.
    """
    selected = tuple(checks) if checks is not None else get_quality_checks(mode)
    if mode not in VALIDATION_MODES:
        raise ValueError(f"Unsupported validation mode {mode!r}")
    started_at = _utcnow()
    started = perf_counter()
    neo4j = get_neo4j_info(check_timeout_seconds or 5.0)
    neo4j_version = neo4j.get("version")
    params: dict[str, Any] = {
        "invalid_regex": INVALID_WELLCODE_CYPHER_RE,
        "parser_version": PARSER_VERSION,
        "sample_limit": max(1, int(sample_limit)),
    }
    if mode == FAST_MODE:
        params.update(FAST_DEFAULTS)
    if expectations:
        params.update(expectations)

    results: list[dict[str, Any]] = []
    for check in selected:
        elapsed = perf_counter() - started
        remaining = None if deadline_seconds is None else max(0.0, deadline_seconds - elapsed)
        if remaining is not None and remaining <= 0:
            result = _deadline_result(check, mode, neo4j_version)
            results.append(result)
            if progress:
                progress("start", result)
                progress("end", result)
            break

        timeout = check_timeout_seconds
        if remaining is not None:
            timeout = remaining if timeout is None else min(timeout, remaining)
        start_event = {
            "name": check.name,
            "mode": mode,
            "started_at": _utcnow(),
            "timeout_seconds": timeout,
            "neo4j_version": neo4j_version,
        }
        if progress:
            progress("start", start_event)
        result = _run_one_check(
            check,
            mode=mode,
            params=params,
            timeout_seconds=timeout,
            neo4j_version=neo4j_version,
        )
        results.append(result)
        if progress:
            progress("end", result)
        if stop_on_error and result["status"] in {"error", "timeout"}:
            break

    return ValidationReport(
        mode=mode,
        started_at=started_at,
        finished_at=_utcnow(),
        duration_ms=round((perf_counter() - started) * 1000),
        neo4j=neo4j,
        check_timeout_seconds=check_timeout_seconds,
        deadline_seconds=deadline_seconds,
        stop_on_error=stop_on_error,
        checks=results,
    )


def run_quality_checks(sample_limit: int = 20) -> list[dict[str, Any]]:
    """Backward-compatible exhaustive API used by older callers.

    New command-line callers should use :func:`run_quality_validation` and
    choose an explicit mode/timeout/deadline.
    """
    return run_quality_validation(
        mode=OFFLINE_MODE,
        sample_limit=sample_limit,
    ).checks


def has_quality_failures(results: Sequence[Mapping[str, Any]]) -> bool:
    return any(
        result.get("severity") == "error"
        and result.get("status") in {"fail", "error", "timeout"}
        for result in results
    )
