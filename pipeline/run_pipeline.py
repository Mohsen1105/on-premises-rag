"""
End-to-end pipeline: relational DB → CSV → Neo4j graph → embeddings.

Steps:
  1. extract  — export tables from RDBMS to CSV (optional if CSVs already exist)
  2. load     — MERGE nodes/relationships into Neo4j
  3. embed    — generate vector embeddings for semantic search

Usage:
  python -m pipeline.run_pipeline --step all
  python -m pipeline.run_pipeline --step load --step embed
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from pipeline.extract_from_rdbms import export_tables
from pipeline.extract_operations import run_backfill
from pipeline.generate_embeddings import run_embedding_job
from pipeline.load_graph import run_load
from pipeline.sync_incremental import run_sync

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run graph RAG data pipeline")
    parser.add_argument(
        "--step",
        action="append",
        choices=["extract", "load", "operations", "embed", "sync", "ingest", "all"],
        default=None,
        help="Pipeline step(s) to run",
    )
    parser.add_argument("--import-dir", type=Path, default=Path("graph-db/import"))
    parser.add_argument("--conn-string", default=None)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--confirmed-corrected-views", action="store_true")
    parser.add_argument("--allow-legacy-export", action="store_true")
    args = parser.parse_args()

    steps = set(args.step or ["all"])
    if "all" in steps:
        steps = {"extract", "load", "operations", "embed"}

    if "extract" in steps:
        logger.info("=== Step 1: Extract from relational DB ===")
        export_tables(
            args.import_dir,
            args.conn_string,
            confirmed_corrected_views=args.confirmed_corrected_views,
        )

    if "load" in steps:
        logger.info("=== Step 2: Load graph into Neo4j ===")
        run_load(
            args.import_dir,
            args.batch_size,
            allow_legacy_export=args.allow_legacy_export,
        )

    if "operations" in steps:
        logger.info("=== Extract operation/event evidence ===")
        run_backfill(args.batch_size)

    if "embed" in steps:
        logger.info("=== Step 3: Generate embeddings ===")
        run_embedding_job()

    if "sync" in steps:
        logger.info("=== Incremental sync (new CSV rows + embed) ===")
        run_sync(
            args.import_dir,
            args.batch_size,
            allow_legacy_export=args.allow_legacy_export,
        )

    if "ingest" in steps:
        logger.info("=== Ingest user submission JSON files ===")
        from pipeline.ingest_user_data import DEFAULT_DIR, ingest_path
        target = Path("data/submissions")
        files = sorted(target.glob("*.json")) if target.exists() else []
        if not files and DEFAULT_DIR.exists():
            files = sorted(DEFAULT_DIR.glob("*.json"))
        for path in files:
            ingest_path(path)
        if not files:
            logger.warning("No JSON files in data/submissions/")


if __name__ == "__main__":
    main()
