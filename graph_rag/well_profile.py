"""Well profile and map data for explorer UI."""

from __future__ import annotations

from typing import Any

from graph_rag.bit_types import BIT_TYPE_DISPLAY, BIT_TYPE_OPTIONAL_MATCH
from graph_rag.dataset_filter import well_dataset_filter
from graph_rag.neo4j_client import get_driver
from graph_rag.wells import resolve_wellcode
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE, normalize_wellcode


def _serialize(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def get_well_profile(wellcode: str, recent_limit: int = 15) -> dict | None:
    code = resolve_wellcode(wellcode)
    if not code:
        return None

    w_ds, w_params = well_dataset_filter("w")
    with get_driver().session() as session:
        header = session.run(
            f"""
            MATCH (w:Well {{wellcode: $code}})
            WHERE 1 = 1{w_ds}
            OPTIONAL MATCH (w)-[:HAS_DAILY_REPORT]->(dr:DailyReport)
            WITH w, count(dr) AS reportCount, min(dr.date) AS firstReport, max(dr.date) AS lastReport
            RETURN w.wellcode AS wellcode, w.rig AS rig, w.contractor AS contractor,
                   w.area AS area, w.location AS location, w.wellType AS wellType,
                   w.startDate AS startDate, w.endDate AS endDate,
                   w.xutm AS xutm, w.yutm AS yutm,
                   reportCount, firstReport, lastReport
            """,
            code=code,
            **w_params,
        ).single()
        if not header:
            return None

        profile = {k: _serialize(v) for k, v in dict(header).items()}

        bit_row = session.run(
            f"""
            MATCH (b:BitRecord {{wellcode: $code}})
            {BIT_TYPE_OPTIONAL_MATCH}
            WITH DISTINCT {BIT_TYPE_DISPLAY} AS bitType
            RETURN collect(DISTINCT bitType) AS bitTypes
            """,
            code=code,
        ).single()
        profile["bitTypes"] = sorted(
            str(v) for v in (bit_row.get("bitTypes") or []) if v is not None
        )

        mud_row = session.run(
            """
            MATCH (w:Well {wellcode: $code})-[:HAS_DAILY_REPORT]->(dr)-[:USED_MUD]->(m:MudProperties)
            RETURN collect(DISTINCT m.mudTypeName) AS mudTypes
            """,
            code=code,
        ).single()
        profile["mudTypes"] = sorted(
            str(v) for v in (mud_row.get("mudTypes") or []) if v
        )

        recent = session.run(
            """
            MATCH (w:Well {wellcode: $code})-[:HAS_DAILY_REPORT]->(dr:DailyReport)
            RETURN dr.date AS date, dr.summary AS summary, dr.morningDepth AS depth,
                   dr.fromPoint AS fromPoint, dr.toPoint AS toPoint
            ORDER BY dr.date DESC
            LIMIT $limit
            """,
            code=code,
            limit=recent_limit,
        )
        profile["recentReports"] = [
            {k: _serialize(v) for k, v in dict(row).items()} for row in recent
        ]

    return profile


def get_wells_map(limit: int = 5000, q: str = "") -> list[dict]:
    prefix = normalize_wellcode(q) or ""
    params: dict = {"limit": min(max(limit, 1), 10000)}
    conditions = [
        "w.xutm IS NOT NULL",
        "w.yutm IS NOT NULL",
        "w.wellcode IS NOT NULL",
        "trim(w.wellcode) <> ''",
        "NOT w.wellcode =~ $invalid_wellcode_regex",
        "coalesce(w.excluded_from_crosswalk, false) = false",
    ]
    params["invalid_wellcode_regex"] = INVALID_WELLCODE_CYPHER_RE
    if prefix:
        conditions.append("toUpper(w.wellcode) STARTS WITH $prefix")
        params["prefix"] = prefix
    w_ds, w_params = well_dataset_filter("w")
    if w_ds:
        conditions.append(w_ds.lstrip(" AND "))
    params.update(w_params)
    where = "WHERE " + " AND ".join(conditions)

    with get_driver().session() as session:
        rows = session.run(
            f"""
            MATCH (w:Well)
            {where}
            RETURN w.wellcode AS wellcode, w.xutm AS xutm, w.yutm AS yutm,
                   w.location AS location, w.area AS area, w.rig AS rig
            ORDER BY w.wellcode
            LIMIT $limit
            """,
            **params,
        )
        return [{k: _serialize(v) for k, v in dict(row).items()} for row in rows]
