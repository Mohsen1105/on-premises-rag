"""
Incremental sync: load new daily reports from CSV since last graph date, then embed.

Uses Neo4j max(DailyReport.date) as watermark. Re-import CSV rows with date > watermark,
then runs the embedding job for nodes flagged needsEmbedding=true.

Usage:
  python -m pipeline.sync_incremental
  python -m pipeline.sync_incremental --import-dir graph-db/import
"""

from __future__ import annotations

import argparse
import logging
import shutil
from datetime import date
from pathlib import Path

import pandas as pd
from neo4j import Driver

from graph_rag.config import get_settings
from graph_rag.ddr_contract import DDR_EXPORT_MANIFEST, parse_contract_date, validate_export_manifest
from graph_rag.neo4j_client import get_driver
from pipeline.generate_embeddings import run_embedding_job
from pipeline.load_graph import (
    BATCH_SIZE,
    DEFAULT_IMPORT_DIR,
    _new_load_batch_id,
    _write_quarantine,
    load_bit_data,
    load_general_data,
    load_formation_data,
    load_mud_data,
    repair_bit_relationships,
    require_legacy_target,
    setup_schema,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def get_last_report_date(driver: Driver) -> str | None:
    with driver.session() as session:
        row = session.run(
            "MATCH (d:DailyReport) RETURN max(d.date) AS lastDate"
        ).single()
    if not row or row.get("lastDate") is None:
        return None
    value = row["lastDate"]
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    return str(value)[:10]


def filter_csv_since(
    csv_path: Path,
    since: str,
    out_path: Path,
    *,
    allow_legacy_export: bool = False,
    load_batch_id: str | None = None,
) -> int:
    """Write rows from csv_path with fDate > since to out_path."""
    if not csv_path.exists():
        logger.warning("Missing %s — skipping", csv_path)
        return 0

    df = pd.read_csv(csv_path, on_bad_lines="skip", dtype=str)
    if not any(name in df.columns for name in ("GregorianDate", "gregorian_date", "fDate")):
        logger.warning("%s has no GregorianDate/fDate column", csv_path.name)
        return 0

    contracts = [
        parse_contract_date(row, allow_legacy=allow_legacy_export)
        for _, row in df.iterrows()
    ]
    df["_parsed"] = [value.gregorian_date if value.accepted else None for value in contracts]
    rejected = [
        {
            "row_index": int(index),
            "reason": contract.rejection_reason,
            "WellCode": str(df.iloc[index].get("WellCode", "")),
            "GregorianDate": contract.gregorian_date,
        }
        for index, contract in enumerate(contracts)
        if not contract.accepted
    ]
    _write_quarantine(
        out_path.parent,
        f"incremental_{csv_path.stem}",
        rejected,
        load_batch_id or _new_load_batch_id(),
    )
    since_date = date.fromisoformat(since)
    filtered = df[df["_parsed"].apply(lambda d: d and date.fromisoformat(d) > since_date)]
    filtered = filtered.drop(columns=["_parsed"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if filtered.empty:
        filtered.to_csv(out_path, index=False)
        logger.info("No new rows in %s after %s", csv_path.name, since)
        return 0

    filtered.to_csv(out_path, index=False)
    logger.info("Wrote %s new rows to %s", len(filtered), out_path.name)
    return len(filtered)


def run_sync(
    import_dir: Path = DEFAULT_IMPORT_DIR,
    batch_size: int = BATCH_SIZE,
    *,
    allow_legacy_export: bool = False,
) -> None:
    get_settings()
    validate_export_manifest(import_dir, allow_legacy=allow_legacy_export)
    driver = get_driver()
    require_legacy_target(driver)
    setup_schema(driver)
    load_batch_id = _new_load_batch_id()

    last_date = get_last_report_date(driver)
    if not last_date:
        logger.info("No existing reports — run full pipeline.load_graph instead")
        return

    logger.info("Incremental sync — loading reports after %s", last_date)
    staging = import_dir / ".incremental"
    staging.mkdir(exist_ok=True)
    manifest = import_dir / DDR_EXPORT_MANIFEST
    if manifest.exists():
        shutil.copy2(manifest, staging / DDR_EXPORT_MANIFEST)

    counts = {
        "general": filter_csv_since(
            import_dir / "general_data.csv",
            last_date,
            staging / "general_data.csv",
            allow_legacy_export=allow_legacy_export,
            load_batch_id=load_batch_id,
        ),
        "remarks": filter_csv_since(
            import_dir / "remarks_summary.csv",
            last_date,
            staging / "remarks_summary.csv",
            allow_legacy_export=allow_legacy_export,
            load_batch_id=load_batch_id,
        ),
        "mud": filter_csv_since(
            import_dir / "mud.csv", last_date, staging / "mud.csv",
            allow_legacy_export=allow_legacy_export, load_batch_id=load_batch_id
        ),
        "bit": filter_csv_since(
            import_dir / "bit.csv", last_date, staging / "bit.csv",
            allow_legacy_export=allow_legacy_export, load_batch_id=load_batch_id
        ),
        "formation": filter_csv_since(
            import_dir / "formation.csv",
            last_date,
            staging / "formation.csv",
            allow_legacy_export=allow_legacy_export,
            load_batch_id=load_batch_id,
        ),
    }

    if not any(counts.values()):
        logger.info("No new CSV rows — running embed job for any pending summaries")
        run_embedding_job()
        return

    if counts["general"]:
        load_general_data(
            driver,
            staging,
            batch_size,
            load_batch_id,
            allow_legacy_export=allow_legacy_export,
        )
    if counts["mud"]:
        load_mud_data(
            driver,
            staging,
            batch_size,
            load_batch_id,
            allow_legacy_export=allow_legacy_export,
        )
    if counts["bit"]:
        load_bit_data(
            driver,
            staging,
            batch_size,
            load_batch_id,
            allow_legacy_export=allow_legacy_export,
        )
        repair_bit_relationships(driver)
    if counts["formation"]:
        load_formation_data(
            driver,
            staging,
            batch_size,
            load_batch_id,
            allow_legacy_export=allow_legacy_export,
        )

    logger.info("=== Embedding new/changed summaries ===")
    run_embedding_job()
    new_last = get_last_report_date(driver)
    logger.info("Sync complete — graph through %s", new_last)


def main() -> None:
    parser = argparse.ArgumentParser(description="Incremental graph sync from CSV exports")
    parser.add_argument("--import-dir", type=Path, default=DEFAULT_IMPORT_DIR)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--allow-legacy-export", action="store_true")
    args = parser.parse_args()
    run_sync(args.import_dir, args.batch_size, allow_legacy_export=args.allow_legacy_export)


if __name__ == "__main__":
    main()
