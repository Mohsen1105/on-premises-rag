"""Validate OIL AI read/export query surfaces.

Usage:
  python scripts/validate_oilai_exports.py
  python scripts/validate_oilai_exports.py --fail-empty
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph_rag.oilai_read import (
    list_oilai_daily_reports,
    list_oilai_event_candidates,
    list_oilai_formation_facts,
    list_oilai_knowledge_evidence,
    list_oilai_operation_blocks,
    list_oilai_wells,
)


EXPORT_CHECKS = (
    ("wells", list_oilai_wells),
    ("daily_reports", list_oilai_daily_reports),
    ("formation_facts", list_oilai_formation_facts),
    ("operation_blocks", list_oilai_operation_blocks),
    ("event_candidates", list_oilai_event_candidates),
    ("knowledge_evidence", list_oilai_knowledge_evidence),
)

PROVENANCE_KEYS = {"source_system", "source_object", "load_batch_id", "loaded_at", "provenance_status"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run smoke checks for OIL AI export queries")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--fail-empty", action="store_true", help="Backward-compatible alias")
    parser.add_argument(
        "--require-supported-nonempty",
        action="store_true",
        help="Require all six Phase 0 surfaces to be nonempty when the graph has supporting source data",
    )
    args = parser.parse_args()

    results = []
    failed = False
    for name, func in EXPORT_CHECKS:
        rows = func(limit=args.limit)
        count = len(rows)
        require_nonempty = args.fail_empty or args.require_supported_nonempty
        row_errors = []
        for index, row in enumerate(rows):
            missing_keys = sorted((PROVENANCE_KEYS | {"evidence_text"}) - set(row))
            if missing_keys:
                row_errors.append({"row": index, "missing_keys": missing_keys})
            elif row.get("provenance_status") is None:
                row_errors.append({"row": index, "error": "missing provenance_status value"})
        if require_nonempty and count == 0:
            failed = True
        if row_errors:
            failed = True
        results.append(
            {
                "name": name,
                "count": count,
                "sample": rows[:1],
                "status": "invalid" if row_errors else ("empty" if count == 0 else "ok"),
                "errors": row_errors,
            }
        )
    print(json.dumps({"exports": results}, indent=2, default=str))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
