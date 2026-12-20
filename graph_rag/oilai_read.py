"""Read/export queries for OIL AI Phase 0 graph evidence."""

from __future__ import annotations

from typing import Any

from neo4j import READ_ACCESS

from graph_rag.dataset_filter import report_dataset_filter, well_dataset_filter
from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE, normalize_wellcode


def _serialize(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _rows(cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Run OIL AI evidence queries in Neo4j read access mode only."""
    with get_driver().session(default_access_mode=READ_ACCESS) as session:
        return [{k: _serialize(v) for k, v in dict(row).items()} for row in session.run(cypher, **params)]


def _bounds(limit: int, skip: int) -> tuple[int, int]:
    return min(max(int(limit), 1), 1000), max(int(skip), 0)


def _date_filters(alias: str, params: dict[str, Any], date_from: str | None, date_to: str | None) -> list[str]:
    filters: list[str] = []
    if date_from:
        filters.append(f"{alias}.date >= date($date_from)")
        params["date_from"] = date_from[:10]
    if date_to:
        filters.append(f"{alias}.date <= date($date_to)")
        params["date_to"] = date_to[:10]
    return filters


def _wellcode_filter(alias: str, params: dict[str, Any], wellcode: str | None) -> list[str]:
    code = normalize_wellcode(wellcode)
    if not code:
        return ["false"] if wellcode and str(wellcode).strip() else []
    params["wellcode"] = code
    return [f"{alias}.wellcode = $wellcode"]


def _valid_well_filter(alias: str = "w") -> str:
    return (
        f"{alias}.wellcode IS NOT NULL "
        f"AND trim({alias}.wellcode) <> '' "
        f"AND NOT {alias}.wellcode =~ $invalid_wellcode_regex "
        f"AND coalesce({alias}.excluded_from_crosswalk, false) = false"
    )


def list_oilai_wells(q: str = "", limit: int = 200, skip: int = 0) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [_valid_well_filter("w")]
    w_ds, w_params = well_dataset_filter("w")
    if w_ds:
        filters.append(w_ds.lstrip(" AND "))
        params.update(w_params)
    if q:
        params["q"] = q.strip().upper()
        filters.append("toUpper(w.wellcode) CONTAINS $q")
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (w:Well)
        {where}
        OPTIONAL MATCH (w)-[:HAS_DAILY_REPORT]->(d:DailyReport)
        WITH w, count(d) AS report_count, min(d.date) AS first_report_date, max(d.date) AS last_report_date
        RETURN w.wellcode AS wellcode,
               w.wellcode AS source_text,
               w.wellcode AS evidence_text,
               w.source_wellcode AS source_wellcode,
               w.rig AS rig,
               w.contractor AS contractor,
               w.area AS area,
               w.location AS location,
               w.startDate AS start_date,
               w.endDate AS end_date,
               report_count,
               first_report_date,
               last_report_date,
               w.source_system AS source_system,
               w.source_table AS source_table,
               w.source_object AS source_object,
               w.source_key AS source_key,
               w.load_batch_id AS load_batch_id,
               w.loaded_at AS loaded_at,
               w.provenance_status AS provenance_status
        ORDER BY w.wellcode
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_daily_reports(
    wellcode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    q: str = "",
    limit: int = 200,
    skip: int = 0,
) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [
        "d.wellcode IS NOT NULL",
        "trim(d.wellcode) <> ''",
        "NOT d.wellcode =~ $invalid_wellcode_regex",
        "coalesce(d.excluded_from_crosswalk, false) = false",
        _valid_well_filter("w"),
    ]
    filters.extend(_wellcode_filter("d", params, wellcode))
    filters.extend(_date_filters("d", params, date_from, date_to))
    r_ds, r_params = report_dataset_filter("d")
    if r_ds:
        filters.append(r_ds.lstrip(" AND "))
        params.update(r_params)
    if q:
        params["q"] = q.strip().lower()
        filters.append(
            "(toLower(coalesce(d.summary, '')) CONTAINS $q "
            "OR toLower(coalesce(d.dailyReport, '')) CONTAINS $q)"
        )
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
        {where}
        AND w.wellcode = d.wellcode
        RETURN d.wellcode AS wellcode,
               d.date AS date,
               d.summary AS summary,
               d.dailyReport AS daily_report,
               d.dailyReport AS source_text,
               d.dailyReport AS evidence_text,
               d.summary AS summary_evidence_text,
               d.fromPoint AS from_point,
               d.toPoint AS to_point,
               d.morningDepth AS morning_depth,
               true AS linked_to_well,
               d.source_system AS source_system,
               d.source_table AS source_table,
               d.source_object AS source_object,
               d.source_key AS source_key,
               d.source_wellcode AS source_wellcode,
               d.source_date AS source_date,
               d.source_calendar AS source_calendar,
               d.date_quality_status AS date_quality_status,
               d.load_batch_id AS load_batch_id,
               d.loaded_at AS loaded_at,
               d.provenance_status AS provenance_status,
               d.well_resolution_status AS well_resolution_status
        ORDER BY d.wellcode, d.date
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_formation_facts(
    wellcode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 200,
    skip: int = 0,
) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [_valid_well_filter("w")]
    filters.extend(_wellcode_filter("w", params, wellcode))
    filters.extend(_date_filters("f", params, date_from, date_to))
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (f:Formation)-[:PENETRATED_IN]->(w:Well)
        {where}
        OPTIONAL MATCH (d:DailyReport)-[:IN_FORMATION]->(f)
        RETURN w.wellcode AS wellcode,
               f.date AS date,
               f.source_text AS source_text,
               coalesce(
                   f.source_text,
                   coalesce(f.formationName, f.formationCode, '') +
                   CASE WHEN f.lithology IS NULL THEN '' ELSE ' | ' + f.lithology END +
                   CASE WHEN f.depthPoint IS NULL THEN '' ELSE ' @ ' + toString(f.depthPoint) END
               ) AS evidence_text,
               f.recordId AS record_id,
               f.formation_source_id AS formation_source_id,
               f.formationCode AS formation_code,
               f.formationName AS formation_name,
               f.lithology_source_id AS lithology_source_id,
               f.lithology AS lithology,
               f.depthPoint AS depth_point,
               f.source_depth_value AS source_depth_value,
               f.depth_unit AS depth_unit,
               f.depth_datum AS depth_datum,
               d.date AS report_date,
               f.source_system AS source_system,
               f.source_table AS source_table,
               f.source_object AS source_object,
               f.source_key AS source_key,
               f.source_wellcode AS source_wellcode,
               f.source_date AS source_date,
               f.source_calendar AS source_calendar,
               f.date_quality_status AS date_quality_status,
               f.load_batch_id AS load_batch_id,
               f.loaded_at AS loaded_at,
               f.provenance_status AS provenance_status
        ORDER BY w.wellcode, f.date, f.depthPoint
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_operation_blocks(
    wellcode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    q: str = "",
    limit: int = 200,
    skip: int = 0,
) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [
        "op.wellcode IS NOT NULL",
        "trim(op.wellcode) <> ''",
        "NOT op.wellcode =~ $invalid_wellcode_regex",
        "coalesce(op.excluded_from_crosswalk, false) = false",
        _valid_well_filter("w"),
    ]
    filters.extend(_wellcode_filter("op", params, wellcode))
    filters.extend(_date_filters("op", params, date_from, date_to))
    if q:
        params["q"] = q.strip().lower()
        filters.append(
            "(toLower(coalesce(op.activity_path, '')) CONTAINS $q "
            "OR toLower(coalesce(op.description, '')) CONTAINS $q "
            "OR toLower(coalesce(op.source_text, '')) CONTAINS $q)"
        )
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_OPERATION_BLOCK]->(op:OperationBlock)
        {where}
        AND w.wellcode = op.wellcode AND d.wellcode = op.wellcode
        RETURN op.id AS id,
               op.wellcode AS wellcode,
               op.date AS date,
               op.block_index AS block_index,
               op.block_order AS block_order,
               op.section AS section,
               op.activity_path AS activity_path,
               op.description AS description,
               op.source_text AS source_text,
               op.evidence_text AS evidence_text,
               op.confidence AS confidence,
               d.source_key AS daily_report_source_key,
               op.source_system AS source_system,
               op.source_table AS source_table,
               op.source_object AS source_object,
               op.source_key AS source_key,
               op.source_wellcode AS source_wellcode,
               op.source_date AS source_date,
               op.source_calendar AS source_calendar,
               op.date_quality_status AS date_quality_status,
               op.load_batch_id AS load_batch_id,
               op.loaded_at AS loaded_at,
               op.provenance_status AS provenance_status,
               op.parser_version AS parser_version
        ORDER BY op.wellcode, op.date, op.block_index
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_event_candidates(
    wellcode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    event_type: str = "",
    limit: int = 200,
    skip: int = 0,
) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [
        "e.wellcode IS NOT NULL",
        "trim(e.wellcode) <> ''",
        "NOT e.wellcode =~ $invalid_wellcode_regex",
        "coalesce(e.excluded_from_crosswalk, false) = false",
        _valid_well_filter("w"),
        "e.is_candidate = true",
        "e.canonical_status = 'candidate'",
    ]
    filters.extend(_wellcode_filter("e", params, wellcode))
    filters.extend(_date_filters("e", params, date_from, date_to))
    if event_type:
        params["event_type"] = event_type.strip().lower()
        filters.append("toLower(coalesce(e.event_type_candidate, '')) CONTAINS $event_type")
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)-[:HAS_EVENT_CANDIDATE]->(e:EventCandidate)
        {where}
        AND w.wellcode = e.wellcode AND d.wellcode = e.wellcode
        OPTIONAL MATCH (e)-[:EVIDENCED_BY]->(op:OperationBlock)
        RETURN e.id AS id,
               e.wellcode AS wellcode,
               e.date AS date,
               e.event_family_candidate AS event_family_candidate,
               e.event_type_candidate AS event_type_candidate,
               e.confidence AS confidence,
               e.matched_terms AS matched_terms,
               e.matched_rules AS matched_rules,
               e.rule_version AS rule_version,
               e.source_text AS source_text,
               e.evidence_text AS evidence_text,
               e.canonical_status AS canonical_status,
               e.is_candidate AS is_candidate,
               op.id AS operation_block_id,
               op.activity_path AS activity_path,
               e.source_system AS source_system,
               e.source_table AS source_table,
               e.source_object AS source_object,
               e.source_key AS source_key,
               e.source_wellcode AS source_wellcode,
               e.source_date AS source_date,
               e.source_calendar AS source_calendar,
               e.date_quality_status AS date_quality_status,
               e.load_batch_id AS load_batch_id,
               e.loaded_at AS loaded_at,
               e.provenance_status AS provenance_status,
               e.parser_version AS parser_version
        ORDER BY e.wellcode, e.date, e.confidence DESC
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_knowledge_evidence(
    wellcode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    q: str = "",
    limit: int = 200,
    skip: int = 0,
) -> list[dict[str, Any]]:
    limit, skip = _bounds(limit, skip)
    params: dict[str, Any] = {
        "limit": limit,
        "skip": skip,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    filters = [
        "d.wellcode IS NOT NULL",
        "trim(d.wellcode) <> ''",
        "NOT d.wellcode =~ $invalid_wellcode_regex",
        "coalesce(d.excluded_from_crosswalk, false) = false",
        _valid_well_filter("w"),
        "d.summary IS NOT NULL",
        "trim(d.summary) <> ''",
    ]
    filters.extend(_wellcode_filter("d", params, wellcode))
    filters.extend(_date_filters("d", params, date_from, date_to))
    r_ds, r_params = report_dataset_filter("d")
    if r_ds:
        filters.append(r_ds.lstrip(" AND "))
        params.update(r_params)
    if q:
        params["q"] = q.strip().lower()
        filters.append("toLower(d.summary) CONTAINS $q")
    where = "WHERE " + " AND ".join(filters)
    return _rows(
        f"""
        MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
        {where}
        AND w.wellcode = d.wellcode
        RETURN d.wellcode AS wellcode,
               d.date AS date,
               'daily_report_summary' AS evidence_kind,
               d.summary AS source_text,
               d.summary AS evidence_text,
               d.embedding IS NOT NULL AS has_embedding,
               size(d.summary) AS summary_length,
               d.source_system AS source_system,
               d.source_table AS source_table,
               d.source_object AS source_object,
               d.source_key AS source_key,
               d.source_wellcode AS source_wellcode,
               d.source_date AS source_date,
               d.source_calendar AS source_calendar,
               d.date_quality_status AS date_quality_status,
               d.load_batch_id AS load_batch_id,
               d.loaded_at AS loaded_at,
               d.provenance_status AS provenance_status
        ORDER BY d.wellcode, d.date
        SKIP $skip LIMIT $limit
        """,
        params,
    )


def list_oilai_daily_report_summary_evidence(
    *,
    wellcode: str,
    date_from: str,
    date_to: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Read only source-keyed DailyReport summaries for the Phase 2F contract.

    This intentionally does not consult the interactive-session dataset context:
    the OIL AI Core evidence contract is pinned to the production Graph RAG
    evidence set, uses a normalized exact Well code, and cannot traverse to
    operation blocks or candidate events.
    """
    normalized = normalize_wellcode(wellcode, required=True)
    limit, _ = _bounds(limit, 0)
    params: dict[str, Any] = {
        "wellcode": normalized,
        "date_from": date_from[:10],
        "date_to": date_to[:10],
        "limit": limit,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
    }
    return _rows(
        """
        MATCH (w:Well {wellcode: $wellcode})-[:HAS_DAILY_REPORT]->(d:DailyReport)
        WHERE w.wellcode IS NOT NULL
          AND trim(w.wellcode) <> ''
          AND NOT w.wellcode =~ $invalid_wellcode_regex
          AND coalesce(w.excluded_from_crosswalk, false) = false
          AND d.wellcode = $wellcode
          AND coalesce(d.excluded_from_crosswalk, false) = false
          AND d.summary IS NOT NULL
          AND trim(d.summary) <> ''
          AND d.source_key IS NOT NULL
          AND trim(toString(d.source_key)) <> ''
          AND d.date >= date($date_from)
          AND d.date <= date($date_to)
        RETURN d.date AS date,
               'daily_report_summary' AS evidence_kind,
               d.summary AS summary,
               d.source_key AS source_key,
               d.source_system AS source_system,
               d.source_object AS source_object,
               d.source_date AS source_date,
               d.source_calendar AS source_calendar
        ORDER BY d.date
        LIMIT $limit
        """,
        params,
    )
