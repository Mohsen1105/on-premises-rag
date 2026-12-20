"""Safely inspect, exclude, or remove SQL-console-noise ``Well`` nodes.

Default behavior is a dry run. To change the graph, pass --execute and choose
--mode exclude (default) or --mode delete. Delete only detaches/deletes the
matched Well node id(s), never neighboring DailyReport or fact nodes.

Usage:
  python scripts/cleanup_bogus_wellcode.py
  python scripts/cleanup_bogus_wellcode.py --execute --mode exclude
  python scripts/cleanup_bogus_wellcode.py --execute --mode delete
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

DEFAULT_BOGUS_WELLCODES = (
    "(6306 rows affected)",
    "COMPLETION TIME: 2025-11-07T11:37:47.8770515+03:30",
)

INSPECT_CYPHER = """
MATCH (w:Well)
WHERE any(wellcode IN $wellcodes WHERE toLower(w.wellcode) = toLower(wellcode))
OPTIONAL MATCH (w)-[r]-(other)
RETURN elementId(w) AS element_id,
       labels(w) AS labels,
       properties(w) AS properties,
       collect({
           rel_element_id: elementId(r),
           rel_type: type(r),
           direction: CASE WHEN r IS NULL THEN null WHEN elementId(startNode(r)) = elementId(w) THEN 'out' ELSE 'in' END,
           other_element_id: elementId(other),
           other_labels: labels(other),
           other_key: coalesce(other.wellcode, other.id, other.recordId, elementId(other)),
           rel_properties: properties(r)
       }) AS relationships
ORDER BY element_id
"""

EXCLUDE_CYPHER = """
UNWIND $element_ids AS element_id
MATCH (w:Well)
WHERE elementId(w) = element_id
SET w.excluded_from_crosswalk = true,
    w.exclusion_reason = 'sql_console_noise_wellcode',
    w.excluded_at = datetime()
RETURN count(w) AS affected
"""

DELETE_CYPHER = """
UNWIND $element_ids AS element_id
MATCH (w:Well)
WHERE elementId(w) = element_id
WITH collect(w) AS nodes
WITH nodes, size(nodes) AS affected
FOREACH (w IN nodes | DETACH DELETE w)
RETURN affected
"""


def _safe_relationships(relationships: list[dict]) -> list[dict]:
    return [rel for rel in relationships if rel.get("rel_element_id") is not None]


def inspect_bogus_nodes(wellcodes: list[str]) -> list[dict]:
    with get_driver().session() as session:
        rows = [dict(row) for row in session.run(INSPECT_CYPHER, wellcodes=wellcodes)]
    for row in rows:
        row["relationships"] = _safe_relationships(row.get("relationships") or [])
    return rows


def inspect_bogus_node(wellcode: str) -> list[dict]:
    """Backward-compatible single-value inspection helper."""
    return inspect_bogus_nodes([wellcode])


def backup_payload(payload: list[dict], backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = backup_dir / f"bogus_wellcode_backup_{stamp}.json"
    artifact = {
        "artifact_type": "phase0_bogus_well_backup_and_rollback",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "nodes": payload,
        "rollback_cypher": (
            "UNWIND $element_ids AS element_id MATCH (w:Well) "
            "WHERE elementId(w) = element_id "
            "REMOVE w.excluded_from_crosswalk, w.exclusion_reason, w.excluded_at"
        ),
        "rollback_parameters": {
            "element_ids": [row["element_id"] for row in payload],
        },
    }
    path.write_text(json.dumps(artifact, indent=2, default=str), encoding="utf-8")
    return path


def apply_action(element_ids: list[str], mode: str) -> int:
    cypher = EXCLUDE_CYPHER if mode == "exclude" else DELETE_CYPHER
    with get_driver().session() as session:
        row = session.run(cypher, element_ids=element_ids).single()
    return int(row["affected"]) if row and row.get("affected") is not None else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Safely handle SQL-console-noise Well nodes")
    parser.add_argument(
        "--wellcode",
        action="append",
        dest="wellcodes",
        help="Exact bogus value; repeat to inspect multiple values (defaults to both known live values)",
    )
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    parser.add_argument("--execute", action="store_true", help="Actually apply --mode after writing backup")
    parser.add_argument("--mode", choices=["exclude", "delete"], default="exclude")
    parser.add_argument(
        "--owner-approved-delete",
        action="store_true",
        help="Required with --mode delete to record explicit product-owner approval",
    )
    args = parser.parse_args()

    wellcodes = args.wellcodes or list(DEFAULT_BOGUS_WELLCODES)
    payload = inspect_bogus_nodes(wellcodes)
    print(json.dumps({"matched": len(payload), "nodes": payload}, indent=2, default=str))

    if not payload:
        print("No matching bogus Well node found.")
        return 0

    backup_path = backup_payload(payload, args.backup_dir)
    print(f"Backup written: {backup_path}")

    if not args.execute:
        print("Dry run only. Re-run with --execute to apply the selected mode.")
        return 0

    if args.mode == "delete" and not args.owner_approved_delete:
        parser.error("--mode delete requires --owner-approved-delete")

    element_ids = [str(row["element_id"]) for row in payload]
    affected = apply_action(element_ids, args.mode)
    print(f"{args.mode} affected Well nodes: {affected}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
