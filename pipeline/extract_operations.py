"""Backfill OperationBlock and EventCandidate evidence from existing reports.

Usage:
  python -m pipeline.extract_operations
  python -m pipeline.extract_operations --batch-size 1000 --max-batches 10
"""

from __future__ import annotations

import argparse
import logging

from graph_rag.config import get_settings
from graph_rag.neo4j_client import get_driver
from graph_rag.operation_extraction import PARSER_VERSION
from pipeline.load_graph import BATCH_SIZE, _new_load_batch_id, setup_schema, write_operation_evidence

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

FETCH_REPORTS = """
MATCH (d:DailyReport)
WHERE coalesce(d.source_database, '') <> 'Drilling3'
  AND d.dailyReport IS NOT NULL
  AND trim(d.dailyReport) <> ''
  AND d.operation_parse_status = 'pending'
RETURN d.wellcode AS wellcode,
       toString(d.date) AS date,
       d.dailyReport AS dailyReport,
       d.source_system AS source_system,
       d.source_table AS source_table,
       d.source_table AS daily_report_source_table,
       d.source_object AS source_object,
       d.source_key AS source_key,
       d.source_wellcode AS source_wellcode,
       d.source_date AS source_date,
       d.source_calendar AS source_calendar,
       d.date_quality_status AS date_quality_status,
       d.provenance_status AS provenance_status
LIMIT $limit
"""

PREPARE_PENDING = """
MATCH (d:DailyReport)
WHERE coalesce(d.source_database, '') <> 'Drilling3'
  AND d.dailyReport IS NOT NULL
  AND trim(d.dailyReport) <> ''
  AND (d.operation_parser_version IS NULL OR d.operation_parser_version <> $parser_version)
  AND coalesce(d.operation_parse_status, '') <> 'pending'
SET d.operation_parse_status = 'pending'
RETURN count(d) AS pending
"""


def fetch_reports(limit: int) -> list[dict]:
    with get_driver().session() as session:
        return [
            dict(row)
            for row in session.run(
                FETCH_REPORTS,
                limit=limit,
                parser_version=PARSER_VERSION,
            )
        ]


def run_backfill(batch_size: int = BATCH_SIZE, max_batches: int | None = None) -> dict[str, int | str]:
    get_settings()
    driver = get_driver()
    setup_schema(driver)
    with driver.session() as session:
        prepared = session.run(PREPARE_PENDING, parser_version=PARSER_VERSION).single()
        pending_prepared = int(prepared["pending"]) if prepared else 0
    load_batch_id = _new_load_batch_id()
    totals: dict[str, int | str] = {
        "parser_version": PARSER_VERSION,
        "processed": 0,
        "parsed": 0,
        "skipped": 0,
        "failed": 0,
        "operation_blocks": 0,
        "event_candidates": 0,
        "operation_blocks_created": 0,
        "event_candidates_created": 0,
        "duplicates": 0,
        "pending_prepared": pending_prepared,
    }
    batches = 0

    while True:
        if max_batches is not None and batches >= max_batches:
            break
        rows = fetch_reports(batch_size)
        if not rows:
            break
        with driver.session() as session:
            metrics = write_operation_evidence(session, rows, load_batch_id)
        for key, value in metrics.items():
            totals[key] = int(totals.get(key, 0)) + int(value)
        batches += 1
        logger.info(
            "Evidence backfill processed=%s parsed=%s skipped=%s failed=%s "
            "operation_blocks=%s event_candidates=%s duplicates=%s",
            totals["processed"],
            totals["parsed"],
            totals["skipped"],
            totals["failed"],
            totals["operation_blocks"],
            totals["event_candidates"],
            totals["duplicates"],
        )

    totals["batches"] = batches
    totals["load_batch_id"] = load_batch_id
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract operation/event evidence from DailyReport.dailyReport")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--max-batches", type=int, default=None)
    args = parser.parse_args()
    totals = run_backfill(args.batch_size, args.max_batches)
    logger.info("Operation extraction complete - %s", totals)


if __name__ == "__main__":
    main()
