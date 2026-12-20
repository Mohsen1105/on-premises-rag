"""Backfill honest, explicitly partial provenance on legacy graph evidence.

The legacy load did not preserve DDR row identifiers or original calendar
values.  This job therefore never synthesizes a ``source_key`` or claims that
the stored Gregorian-looking date is the original source date.  It records the
known lineage and marks every affected node ``partial_legacy``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE

LABEL_CONFIG = {
    "Well": {
        "source_object": "legacy_graph_well_import",
        "date_quality": "'not_applicable'",
        "extra_match": (
            "AND n.wellcode IS NOT NULL AND trim(n.wellcode) <> '' "
            "AND NOT n.wellcode =~ $invalid_regex "
            "AND coalesce(n.excluded_from_crosswalk, false) = false"
        ),
    },
    "DailyReport": {
        "source_object": "DailyRemarks+DailyGeneralData legacy graph import",
        "date_quality": (
            "CASE WHEN n.date IS NULL OR n.date = date('1900-01-01') "
            "OR coalesce(n.hasValidDate, true) = false "
            "THEN 'unresolved_legacy' ELSE 'legacy_unverified' END"
        ),
        "extra_match": "",
    },
    "Formation": {
        "source_object": "legacy DDR-shaped formation CSV import",
        "date_quality": (
            "CASE WHEN n.date IS NULL OR n.date = date('1900-01-01') "
            "THEN 'unresolved_legacy' ELSE 'legacy_unverified' END"
        ),
        "extra_match": "",
    },
}

_PROVENANCE_COMPLETE = """
n.source_system IS NOT NULL
AND (n.source_table IS NOT NULL OR n.source_object IS NOT NULL)
AND n.load_batch_id IS NOT NULL
AND n.loaded_at IS NOT NULL
AND n.provenance_status IS NOT NULL
"""


def _count_query(label: str, extra_match: str) -> str:
    return f"""
    MATCH (n:`{label}`)
    WHERE true {extra_match}
    RETURN count(n) AS total,
           count(CASE WHEN NOT ({_PROVENANCE_COMPLETE}) THEN 1 END) AS eligible,
           count(CASE WHEN {_PROVENANCE_COMPLETE} THEN 1 END) AS preexisting
    """


def inspect() -> list[dict]:
    results: list[dict] = []
    with get_driver().session() as session:
        for label, config in LABEL_CONFIG.items():
            row = session.run(
                _count_query(label, config["extra_match"]),
                invalid_regex=INVALID_WELLCODE_CYPHER_RE,
            ).single()
            results.append({"label": label, **dict(row or {})})
    return results


def _fetch_ids(label: str, extra_match: str, limit: int) -> list[str]:
    query = f"""
    MATCH (n:`{label}`)
    WHERE NOT ({_PROVENANCE_COMPLETE}) {extra_match}
    RETURN elementId(n) AS element_id
    ORDER BY element_id
    LIMIT $limit
    """
    with get_driver().session() as session:
        return [
            row["element_id"]
            for row in session.run(
                query,
                limit=limit,
                invalid_regex=INVALID_WELLCODE_CYPHER_RE,
            )
        ]


def _update_query(label: str, source_object: str, date_quality: str) -> str:
    formation_match = (
        "OPTIONAL MATCH (n)-[:PENETRATED_IN]->(source_well:Well)"
        if label == "Formation"
        else ""
    )
    source_wellcode = (
        "coalesce(n.source_wellcode, source_well.wellcode)"
        if label == "Formation"
        else "coalesce(n.source_wellcode, n.wellcode)"
    )
    formation_metadata = """
    SET n.source_depth_value = coalesce(n.source_depth_value, n.depthPoint),
        n.depth_unit = coalesce(n.depth_unit, 'unknown_legacy'),
        n.depth_datum = coalesce(n.depth_datum, 'unknown_legacy')
    """ if label == "Formation" else ""
    return f"""
    UNWIND $element_ids AS element_id
    MATCH (n:`{label}`)
    WHERE elementId(n) = element_id
    {formation_match}
    SET n.source_system = 'DDR',
        n.source_object = $source_object,
        n.source_wellcode = {source_wellcode},
        n.load_batch_id = $batch_id,
        n.loaded_at = coalesce(n.created_at, n.createdAt, datetime($backfilled_at)),
        n.source_calendar = coalesce(n.source_calendar, 'unknown_legacy'),
        n.date_quality_status = {date_quality},
        n.provenance_status = 'partial_legacy',
        n.provenance_note = $provenance_note,
        n.provenance_backfilled_at = datetime($backfilled_at),
        n.provenance_backfill_batch_id = $batch_id
    {formation_metadata}
    RETURN count(DISTINCT n) AS changed
    """


def apply(batch_id: str, backfilled_at: str, batch_size: int) -> dict[str, int]:
    note = (
        "Legacy graph load preserved business evidence but not the exact DDR row key "
        "or original source calendar/date; source_key and source_date intentionally remain null."
    )
    totals: dict[str, int] = {}
    for label, config in LABEL_CONFIG.items():
        changed = 0
        query = _update_query(label, config["source_object"], config["date_quality"])
        while True:
            element_ids = _fetch_ids(label, config["extra_match"], batch_size)
            if not element_ids:
                break
            with get_driver().session() as session:
                row = session.run(
                    query,
                    element_ids=element_ids,
                    source_object=config["source_object"],
                    batch_id=batch_id,
                    backfilled_at=backfilled_at,
                    provenance_note=note,
                ).single()
                changed += int(row["changed"]) if row else 0
            print(f"{label}: changed={changed}", flush=True)
        totals[label] = changed
    return totals


def write_rollback_artifact(
    inspection: list[dict], batch_id: str, backfilled_at: str, backup_dir: Path
) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = backup_dir / f"legacy_provenance_rollback_{stamp}.json"
    artifact = {
        "artifact_type": "phase0_legacy_provenance_rollback",
        "created_at": backfilled_at,
        "batch_id": batch_id,
        "pre_change_counts": inspection,
        "rollback_cypher": (
            "MATCH (n) WHERE n.provenance_backfill_batch_id=$batch_id "
            "REMOVE n.source_system, n.source_object, "
            "n.load_batch_id, n.loaded_at, n.source_calendar, n.date_quality_status, "
            "n.provenance_status, n.provenance_note, n.provenance_backfilled_at, "
            "n.provenance_backfill_batch_id, n.source_depth_value, n.depth_unit, n.depth_datum"
        ),
        "rollback_parameters": {"batch_id": batch_id},
    }
    path.write_text(json.dumps(artifact, indent=2, default=str), encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill partial legacy provenance")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    parser.add_argument("--batch-id", default=None)
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    backfilled_at = now.isoformat()
    batch_id = args.batch_id or now.strftime("phase0_legacy_provenance_%Y%m%dT%H%M%SZ")
    inspection = inspect()
    print(json.dumps({"batch_id": batch_id, "labels": inspection}, indent=2, default=str))
    artifact = write_rollback_artifact(inspection, batch_id, backfilled_at, args.backup_dir)
    print(f"Rollback artifact written: {artifact}")

    if not args.execute:
        print("Dry run only. Re-run with --execute to backfill eligible legacy nodes.")
        return 0

    totals = apply(batch_id, backfilled_at, max(1, args.batch_size))
    print(json.dumps({"batch_id": batch_id, "changed": totals}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
