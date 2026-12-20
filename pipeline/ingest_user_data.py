"""
Load user-submitted JSON or CSV files into Neo4j.

Usage:
  python -m pipeline.ingest_user_data --file data/submissions/example.json
  python -m pipeline.ingest_user_data --dir data/submissions
  python -m pipeline.ingest_user_data --csv data/submissions/reports.csv --well DEMO-001
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import pandas as pd

from graph_rag.ingest_models import BatchIngestRequest, DailyReportInput, IngestSubmission, WellInput
from graph_rag.ingest_service import ingest_batch, ingest_submission
from graph_rag.wellcodes import normalize_wellcode

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_DIR = Path("data/submissions")


def load_json_file(path: Path) -> IngestSubmission | BatchIngestRequest:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "reports" in data:
        return BatchIngestRequest.model_validate(data)
    return IngestSubmission.model_validate(data)


def load_csv_file(path: Path, wellcode: str, rig: str | None = None) -> BatchIngestRequest:
    df = pd.read_csv(path, on_bad_lines="skip", dtype=str).fillna("")
    code = normalize_wellcode(wellcode, required=True)
    reports = []
    for _, row in df.iterrows():
        summary = str(row.get("summary") or row.get("Summary") or row.get("DailyReport") or "").strip()
        date = str(row.get("date") or row.get("fDate") or row.get("Date") or "").strip()[:10]
        if not summary or not date:
            continue
        reports.append(
            DailyReportInput.model_validate({
                "wellcode": code,
                "date": date,
                "summary": summary,
                "fromPoint": row.get("fromPoint") or row.get("FromPoint") or None,
                "toPoint": row.get("toPoint") or row.get("ToPoint") or None,
                "morningDepth": row.get("morningDepth") or row.get("MorningDepth") or None,
                "mudTypeName": row.get("mudTypeName") or row.get("MudTypeName") or None,
                "bitType": row.get("bitType") or row.get("BitType") or None,
            })
        )
    if not reports:
        raise ValueError(f"No valid rows in {path}")
    return BatchIngestRequest(
        well=WellInput(wellcode=code, rig=rig),
        reports=reports,
    )


def ingest_path(path: Path, wellcode: str | None = None) -> None:
    if path.suffix.lower() == ".json":
        payload = load_json_file(path)
        if isinstance(payload, IngestSubmission):
            result = ingest_submission(payload)
        else:
            result = ingest_batch(payload)
    elif path.suffix.lower() == ".csv":
        if not wellcode:
            raise ValueError(f"--well is required for CSV ingest: {path}")
        result = ingest_batch(load_csv_file(path, wellcode))
    else:
        raise ValueError(f"Unsupported file type: {path}")

    logger.info("%s → %s", path.name, result.message)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest user submission files into Neo4j")
    parser.add_argument("--file", type=Path, help="Single JSON or CSV file")
    parser.add_argument("--dir", type=Path, default=None, help="Directory of JSON files")
    parser.add_argument("--csv", type=Path, help="CSV daily reports (requires --well)")
    parser.add_argument("--well", type=str, default=None, help="Well code for CSV ingest")
    args = parser.parse_args()

    if args.file:
        ingest_path(args.file, args.well)
    elif args.csv:
        ingest_path(args.csv, args.well)
    elif args.dir:
        target = args.dir or DEFAULT_DIR
        for path in sorted(target.glob("*.json")):
            ingest_path(path)
    else:
        if DEFAULT_DIR.exists():
            for path in sorted(DEFAULT_DIR.glob("*.json")):
                ingest_path(path)
        else:
            parser.error("Provide --file, --csv, or create data/submissions/")


if __name__ == "__main__":
    main()
