"""Dry-run, back up, normalize, and relink legacy ``DailyReport`` wellcodes.

The job only changes reports with exactly one case-insensitive match to an
existing valid ``Well`` and refuses the whole normalization step if any target
``(wellcode, date)`` collision exists.  Reports for source-unresolved wellcodes
are retained as evidence and marked out of crosswalks; no ``Well`` is created.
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

DEFAULT_UNRESOLVED_WELLCODES = ("AM-001EXP", "AN-001EXP")

CASE_DRY_RUN_CYPHER = """
MATCH (d:DailyReport)
WHERE NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
OPTIONAL MATCH (candidate:Well)
WHERE toUpper(trim(d.wellcode)) = toUpper(trim(candidate.wellcode))
  AND NOT candidate.wellcode =~ $invalid_regex
  AND coalesce(candidate.excluded_from_crosswalk, false) = false
WITH d, collect(candidate) AS candidates
WHERE size(candidates) = 1
WITH d, head(candidates) AS w
OPTIONAL MATCH (target:DailyReport {wellcode: w.wellcode, date: d.date})
WHERE elementId(target) <> elementId(d)
RETURN elementId(d) AS element_id,
       properties(d) AS properties,
       d.wellcode AS source_wellcode,
       w.wellcode AS normalized_wellcode,
       toString(d.date) AS date,
       elementId(target) AS collision_element_id,
       EXISTS { MATCH (w)-[:HAS_DAILY_REPORT]->(d) } AS already_linked
ORDER BY d.wellcode, d.date
"""

UNRESOLVED_DRY_RUN_CYPHER = """
MATCH (d:DailyReport)
WHERE d.wellcode IN $unresolved_wellcodes
  AND NOT EXISTS { MATCH (:Well {wellcode: d.wellcode}) }
RETURN elementId(d) AS element_id,
       properties(d) AS properties,
       d.wellcode AS source_wellcode,
       toString(d.date) AS date,
       d.well_resolution_status AS previous_status,
       d.resolution_reason AS previous_reason,
       d.excluded_from_crosswalk AS previous_excluded
ORDER BY d.wellcode, d.date
"""

NORMALIZE_CYPHER = """
UNWIND $rows AS row
MATCH (d:DailyReport)
WHERE elementId(d) = row.element_id
MATCH (w:Well {wellcode: row.normalized_wellcode})
SET d.source_wellcode = coalesce(d.source_wellcode, d.wellcode),
    d.wellcode = row.normalized_wellcode,
    d.well_resolution_status = 'resolved_case_normalized',
    d.resolution_reason = 'case_only_match_to_existing_well',
    d.excluded_from_crosswalk = false,
    d.resolved_at = datetime()
MERGE (w)-[:HAS_DAILY_REPORT]->(d)
RETURN count(d) AS changed
"""

MARK_UNRESOLVED_CYPHER = """
UNWIND $element_ids AS element_id
MATCH (d:DailyReport)
WHERE elementId(d) = element_id
SET d.well_resolution_status = 'unresolved',
    d.resolution_reason = 'no_source_backed_well_in_current_ddr_or_graph',
    d.excluded_from_crosswalk = true,
    d.resolution_checked_at = datetime()
RETURN count(d) AS matched
"""


def inspect(unresolved_wellcodes: list[str]) -> tuple[list[dict], list[dict]]:
    with get_driver().session() as session:
        case_rows = [
            dict(row)
            for row in session.run(CASE_DRY_RUN_CYPHER, invalid_regex=INVALID_WELLCODE_CYPHER_RE)
        ]
        unresolved_rows = [
            dict(row)
            for row in session.run(
                UNRESOLVED_DRY_RUN_CYPHER,
                unresolved_wellcodes=unresolved_wellcodes,
            )
        ]
    return case_rows, unresolved_rows


def _needs_unresolved_update(row: dict) -> bool:
    return not (
        row.get("previous_status") == "unresolved"
        and row.get("previous_reason") == "no_source_backed_well_in_current_ddr_or_graph"
        and row.get("previous_excluded") is True
    )


def write_backup(case_rows: list[dict], unresolved_rows: list[dict], backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = backup_dir / f"daily_report_wellcode_backup_{stamp}.json"
    artifact = {
        "artifact_type": "phase0_daily_report_wellcode_backup_and_rollback",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "case_normalization_rows": case_rows,
        "unresolved_rows": unresolved_rows,
        "rollback_note": (
            "Restore the backed-up properties by element_id and remove only "
            "HAS_DAILY_REPORT links whose normalized target had already_linked=false."
        ),
        "rollback_cypher": (
            "UNWIND $rows AS row MATCH (d:DailyReport) WHERE elementId(d)=row.element_id "
            "SET d.wellcode=row.source_wellcode, "
            "d.well_resolution_status=row.properties.well_resolution_status, "
            "d.resolution_reason=row.properties.resolution_reason, "
            "d.excluded_from_crosswalk=row.properties.excluded_from_crosswalk"
        ),
    }
    path.write_text(json.dumps(artifact, indent=2, default=str), encoding="utf-8")
    return path


def apply(case_rows: list[dict], unresolved_rows: list[dict]) -> tuple[int, int, int]:
    conflicts = [row for row in case_rows if row.get("collision_element_id")]
    if conflicts:
        raise RuntimeError(
            f"Refusing normalization because {len(conflicts)} composite-key collision(s) exist"
        )

    unresolved_to_update = [row for row in unresolved_rows if _needs_unresolved_update(row)]
    with get_driver().session() as session:
        changed = 0
        if case_rows:
            result = session.run(NORMALIZE_CYPHER, rows=case_rows).single()
            changed = int(result["changed"]) if result else 0
        marked = 0
        if unresolved_to_update:
            result = session.run(
                MARK_UNRESOLVED_CYPHER,
                element_ids=[row["element_id"] for row in unresolved_to_update],
            ).single()
            marked = int(result["matched"]) if result else 0
    return changed, marked, len(unresolved_rows) - len(unresolved_to_update)


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize/relink case-only DailyReport wellcodes")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    parser.add_argument(
        "--unresolved-wellcode",
        action="append",
        dest="unresolved_wellcodes",
        help="Known source-unresolved code; repeat as needed",
    )
    args = parser.parse_args()

    unresolved_wellcodes = args.unresolved_wellcodes or list(DEFAULT_UNRESOLVED_WELLCODES)
    case_rows, unresolved_rows = inspect(unresolved_wellcodes)
    conflicts = [row for row in case_rows if row.get("collision_element_id")]
    unresolved_to_mark = sum(_needs_unresolved_update(row) for row in unresolved_rows)
    summary = {
        "case_normalization_candidates": len(case_rows),
        "composite_key_conflicts": len(conflicts),
        "unresolved_reports": len(unresolved_rows),
        "unresolved_to_mark": unresolved_to_mark,
        "unresolved_already_marked": len(unresolved_rows) - unresolved_to_mark,
        "case_samples": [
            {
                "element_id": row["element_id"],
                "source_wellcode": row["source_wellcode"],
                "normalized_wellcode": row["normalized_wellcode"],
                "date": row["date"],
            }
            for row in case_rows[:10]
        ],
        "conflict_samples": [
            {
                "element_id": row["element_id"],
                "source_wellcode": row["source_wellcode"],
                "normalized_wellcode": row["normalized_wellcode"],
                "date": row["date"],
                "collision_element_id": row["collision_element_id"],
            }
            for row in conflicts[:10]
        ],
        "unresolved_by_wellcode": {
            code: sum(row["source_wellcode"] == code for row in unresolved_rows)
            for code in unresolved_wellcodes
        },
    }
    print(json.dumps(summary, indent=2, default=str))

    if not case_rows and not unresolved_rows:
        print("No case-normalization or known-unresolved reports found.")
        return 0

    backup_path = write_backup(case_rows, unresolved_rows, args.backup_dir)
    print(f"Backup written: {backup_path}")
    if not args.execute:
        print("Dry run only. Re-run with --execute after reviewing collisions and backup.")
        return 1 if conflicts else 0

    changed, unresolved_marked, unresolved_skipped = apply(case_rows, unresolved_rows)
    print(
        json.dumps(
            {
                "changed": changed,
                "skipped": unresolved_skipped,
                "conflicts": len(conflicts),
                "unresolved_marked": unresolved_marked,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
