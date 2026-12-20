"""Portable logical backup of the manual object layer + audit trail.

Exports every manually-created object (source='manual'), all custom object-type
nodes, and the ChangeLog audit trail to a timestamped JSON file. No downtime and
no APOC required — runs through the Bolt driver.

Usage:
  python -m scripts.backup_objects                 # -> backups/objects-<ts>.json
  python -m scripts.backup_objects --out my.json
"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path

from graph_rag.neo4j_client import get_driver
from graph_rag.object_schema import managed_labels

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _serialize(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def export_objects(out_path: Path) -> dict:
    driver = get_driver()
    payload: dict = {"exportedAt": datetime.utcnow().isoformat(), "labels": {}, "changeLog": []}

    with driver.session() as session:
        for label in managed_labels():
            rows = session.run(
                f"MATCH (n:`{label}`) RETURN properties(n) AS props"
            )
            items = []
            for r in rows:
                props = {k: _serialize(v) for k, v in (r["props"] or {}).items() if k != "embedding"}
                items.append(props)
            payload["labels"][label] = items
            logger.info("Exported %s %s node(s)", len(items), label)

        # manual edits stamped on DDR nodes
        manual_edits = session.run(
            "MATCH (n) WHERE n.manualEdit = true "
            "RETURN labels(n) AS labels, properties(n) AS props"
        )
        payload["manualEdits"] = [
            {"labels": r["labels"],
             "props": {k: _serialize(v) for k, v in (r["props"] or {}).items() if k != "embedding"}}
            for r in manual_edits
        ]

        logs = session.run(
            "MATCH (c:ChangeLog) RETURN properties(c) AS props ORDER BY c.ts DESC LIMIT 10000"
        )
        payload["changeLog"] = [
            {k: _serialize(v) for k, v in (r["props"] or {}).items()} for r in logs
        ]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    logger.info("Wrote backup → %s", out_path)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Logical backup of manual graph objects")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    out = args.out or Path("backups") / f"objects-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    export_objects(out)


if __name__ == "__main__":
    main()
