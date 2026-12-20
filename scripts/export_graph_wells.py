"""Export the valid/exportable Well identities from the read-only Graph RAG graph."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neo4j import Query

from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE

EXPECTED_VALID_WELLS = 6306
FIELDNAMES = ("WellCode", "LocalIdType", "LocalId", "SourceName", "EvidenceRef")

VALID_WELLS_QUERY = """
MATCH (w:Well)
WHERE coalesce(w.excluded_from_crosswalk, false) = false
  AND w.wellcode IS NOT NULL
  AND trim(w.wellcode) <> ''
  AND NOT w.wellcode =~ $invalid_regex
RETURN w.wellcode AS WellCode,
       'wellcode' AS LocalIdType,
       w.wellcode AS LocalId,
       coalesce(w.source_system, '') AS SourceName,
       coalesce(w.source_object, '') AS EvidenceRef
ORDER BY WellCode
"""


def export_wells(output: Path, expected_count: int = EXPECTED_VALID_WELLS) -> int:
    """Write the validated identity-only Well export atomically and return its row count."""
    output = output.resolve()
    temporary = output.with_suffix(f"{output.suffix}.tmp")
    output.parent.mkdir(parents=True, exist_ok=True)
    row_count = 0
    previous_wellcode: str | None = None

    with get_driver().session() as session:
        result = session.run(
            Query(VALID_WELLS_QUERY, timeout=60),
            invalid_regex=INVALID_WELLCODE_CYPHER_RE,
        )
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDNAMES, lineterminator="\n")
            writer.writeheader()
            for record in result:
                row = {name: "" if record[name] is None else str(record[name]) for name in FIELDNAMES}
                if row["WellCode"] == previous_wellcode:
                    raise RuntimeError(f"Duplicate valid WellCode returned by Graph: {row['WellCode']}")
                writer.writerow(row)
                previous_wellcode = row["WellCode"]
                row_count += 1

    if row_count != expected_count:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(
            f"Refusing to publish {output.name}: expected {expected_count} valid Well rows, got {row_count}."
        )
    temporary.replace(output)
    return row_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export valid Graph RAG Well identities to CSV")
    parser.add_argument("--output", type=Path, default=ROOT / "graph_wells.csv")
    parser.add_argument("--expected-count", type=int, default=EXPECTED_VALID_WELLS)
    args = parser.parse_args(argv)
    count = export_wells(args.output, args.expected_count)
    print(f"Exported {count} valid/exportable Well identities to {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
