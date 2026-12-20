"""Export the finalized Drilling2 OIL AI contract to versioned CSV files.

This extractor consumes corrected, read-only views.  It never re-composes a
well identity and refuses to stamp a finalized manifest unless the caller has
explicitly confirmed the upstream calendar/fallback acceptance conditions.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from graph_rag.config import get_settings
from graph_rag.ddr_contract import DDR_EXPORT_CONTRACT_VERSION, DDR_EXPORT_MANIFEST

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# Deployments can override these identifiers with DDR_<FILENAME>_VIEW
# environment variables while retaining the exact exported column contract.
DEFAULT_VIEWS = {
    "wells.csv": "dbo.vw_OILAI_GraphRAG_Wells_v1",
    "general_data.csv": "dbo.vw_OILAI_GraphRAG_DailyGeneral_v1",
    "remarks_summary.csv": "dbo.vw_OILAI_GraphRAG_DailyRemarks_v1",
    "mud.csv": "dbo.vw_OILAI_GraphRAG_Mud_v1",
    "bit.csv": "dbo.vw_OILAI_GraphRAG_Bits_v1",
    "bit_types.csv": "dbo.vw_OILAI_GraphRAG_BitTypes_v1",
    "formation.csv": "dbo.vw_OILAI_GraphRAG_FormationLithology_v1",
}

DATE_FILES = frozenset(
    {"general_data.csv", "remarks_summary.csv", "mud.csv", "bit.csv", "formation.csv"}
)


def _view_identifier(filename: str) -> str:
    env_key = "DDR_" + filename.replace(".", "_").replace("-", "_").upper() + "_VIEW"
    identifier = os.getenv(env_key, DEFAULT_VIEWS[filename]).strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?", identifier):
        raise ValueError(f"Unsafe SQL view identifier for {filename}: {identifier!r}")
    return identifier


def _query_map() -> dict[str, str]:
    return {filename: f"SELECT * FROM {_view_identifier(filename)}" for filename in DEFAULT_VIEWS}


def _require_columns(filename: str, frame: pd.DataFrame) -> None:
    required = {"WellCode"} if filename != "bit_types.csv" else {"BitTypeCode"}
    if filename == "wells.csv":
        required.add("BaseFormId")
    if filename in DATE_FILES:
        required.update(
            {"SourceKey", "GregorianDate", "SourceDate", "SourceCalendar", "DateQualityStatus"}
        )
    if filename == "formation.csv":
        required.update(
            {
                "SourceKey",
                "FormationSourceId",
                "FormationName",
                "LithologyName",
                "DepthValue",
                "DepthUnit",
                "DepthDatum",
            }
        )
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{filename} is missing finalized contract column(s): {', '.join(missing)}")


def get_connection(conn_string: str | None = None):
    settings = get_settings()
    conn = conn_string or settings.rdbms_conn_string
    if not conn:
        raise ValueError(
            "Set RDBMS_CONN_STRING in .env or pass --conn-string. "
            "Example: Driver={ODBC Driver 17 for SQL Server};Server=host;Database=Drilling2;UID=user;PWD=pass"
        )
    import pyodbc

    return pyodbc.connect(conn)


def export_tables(
    output_dir: Path,
    conn_string: str | None = None,
    *,
    confirmed_corrected_views: bool = False,
) -> None:
    if not confirmed_corrected_views:
        raise ValueError(
            "Refusing DDR export until corrected read-only OIL AI views are explicitly confirmed. "
            "Pass --confirmed-corrected-views only after calendar conversion passes and "
            "unflagged load-time DrillDate fallbacks are zero."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    conn = get_connection(conn_string)
    row_counts: dict[str, int] = {}
    quarantinable_date_rows: dict[str, int] = {}
    try:
        for filename, query in _query_map().items():
            logger.info("Exporting %s from %s...", filename, _view_identifier(filename))
            frame = pd.read_sql(query, conn)
            _require_columns(filename, frame)
            frame.to_csv(output_dir / filename, index=False)
            row_counts[filename] = len(frame)
            if filename in DATE_FILES:
                quality = frame["DateQualityStatus"].fillna("").astype(str).str.strip().str.lower()
                quarantinable_date_rows[filename] = int(
                    (~quality.isin({"valid", "verified", "converted_valid"})).sum()
                )
            logger.info("Wrote %s rows to %s", len(frame), output_dir / filename)
    finally:
        conn.close()

    manifest = {
        "contract_version": DDR_EXPORT_CONTRACT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "source_database": "Drilling2",
        "read_only_views": True,
        "well_business_key": "WellCode",
        "well_source_key": "BaseForm.Id",
        "calendar_conversion_status": "passed",
        "unflagged_drilldate_fallback_count": 0,
        "row_counts": row_counts,
        "quarantinable_date_rows": quarantinable_date_rows,
        "views": {filename: _view_identifier(filename) for filename in DEFAULT_VIEWS},
    }
    (output_dir / DDR_EXPORT_MANIFEST).write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    logger.info("Export complete -> %s", output_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export finalized Drilling2 OIL AI views")
    parser.add_argument("--output-dir", type=Path, default=Path("graph-db/import"))
    parser.add_argument("--conn-string", default=None, help="ODBC connection string (overrides .env)")
    parser.add_argument(
        "--confirmed-corrected-views",
        action="store_true",
        help="Confirm calendar conversion passes and no unflagged DrillDate fallbacks remain",
    )
    args = parser.parse_args()
    export_tables(
        args.output_dir,
        args.conn_string,
        confirmed_corrected_views=args.confirmed_corrected_views,
    )


if __name__ == "__main__":
    main()
