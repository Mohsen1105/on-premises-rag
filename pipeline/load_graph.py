"""
Load drilling data from CSV exports (relational DB extracts) into Neo4j.

Expected CSV files in graph-db/import/:
  - general_data.csv      — daily report rows (WellCode, fDate, FromPoint, ToPoint, MorningDepth, ...)
  - remarks_summary.csv   — optional text summaries (WellCode, fDate, DailyReport, Summary)
  - mud.csv               — mud properties per well/date
  - bit.csv               — bit records per well/date
  - bit_types.csv         — optional BitTypes lookup (BitTypeCode → BitName / Description / BitType)

Usage:
  python -m pipeline.load_graph
  python -m pipeline.load_graph --import-dir graph-db/import --batch-size 500
"""

from __future__ import annotations

import argparse
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from neo4j import Driver

from graph_rag.bit_types import pick_csv_field
from graph_rag.config import get_settings
from graph_rag.ddr_contract import parse_contract_date, validate_export_manifest
from graph_rag.neo4j_client import get_driver
from graph_rag.operation_extraction import PARSER_VERSION, extract_event_candidates, extract_operation_blocks
from graph_rag.schema import CONSTRAINTS_CYPHER, VECTOR_INDEX_CYPHER
from graph_rag.wellcodes import compose_ddr_wellcode, normalize_wellcode

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_IMPORT_DIR = Path("graph-db/import")
BATCH_SIZE = 500
SOURCE_SYSTEM = "DDR"


def _new_load_batch_id() -> str:
    return datetime.now(timezone.utc).strftime("graph_load_%Y%m%dT%H%M%SZ")


def require_legacy_target(driver: Driver) -> None:
    with driver.session() as session:
        result = session.run(
            "CALL db.labels() YIELD label WHERE label = 'Drilling3Snapshot' RETURN label"
        )
        if result.single():
            raise ValueError("Legacy CSV import cannot run against a Drilling3 snapshot")


def setup_schema(driver: Driver) -> None:
    with driver.session() as session:
        for statement in CONSTRAINTS_CYPHER.strip().split(";"):
            statement = statement.strip()
            if statement:
                session.run(statement)
        session.run(VECTOR_INDEX_CYPHER)
    logger.info("Schema constraints and vector index ready")


def _parse_date(value) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text[:10] if text else None


def _float_or_none(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pick_text(row, *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value is None or (isinstance(value, float) and pd.isna(value)):
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _extract_wellcode(row, *, allow_legacy_export: bool = False) -> tuple[str | None, str]:
    """Return (normalized graph key, raw source key) for a CSV row.

    The finalized contract uses persisted ``WellCode`` as the business key.
    Composition from ``FieldName``/``WellNo`` is only available behind the
    explicit legacy-export override and is never preferred over ``WellCode``.
    """
    raw = _pick_text(row, "WellCode", "wellcode", "Well")
    if not raw and allow_legacy_export:
        raw = compose_ddr_wellcode(row.get("FieldName"), row.get("WellNo")) or ""
    normalized = normalize_wellcode(raw)
    return normalized, str(raw or "").strip()


def _contract_date(row, *, allow_legacy_export: bool = False):
    return parse_contract_date(row, allow_legacy=allow_legacy_export)


def _write_quarantine(
    import_dir: Path,
    source_file: str,
    rows: list[dict],
    load_batch_id: str,
) -> None:
    if not rows:
        return
    target = import_dir / "quarantine"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{load_batch_id}_{source_file}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, default=str) + "\n")
    logger.warning("Quarantined %s %s row(s) to %s", len(rows), source_file, path)


def _source_key(*parts) -> str:
    return "|".join("" if part is None else str(part).strip() for part in parts)


def load_wells(
    driver: Driver,
    import_dir: Path,
    batch_size: int,
    load_batch_id: str,
    *,
    allow_legacy_export: bool = False,
) -> int:
    """Load source wells using persisted WellCode and BaseForm.Id lineage."""
    path = import_dir / "wells.csv"
    if not path.exists():
        if allow_legacy_export:
            logger.warning("No wells.csv in reviewed legacy export; daily rows may populate Well stubs")
            return 0
        raise FileNotFoundError(f"Missing finalized contract file {path}")

    cypher = """
    UNWIND $rows AS row
    MERGE (w:Well {wellcode: row.wellcode})
    SET w.rig = coalesce(row.rig, w.rig),
        w.contractor = coalesce(row.contractor, w.contractor),
        w.area = coalesce(row.area, w.area),
        w.location = coalesce(row.location, w.location),
        w.wellType = coalesce(row.well_type, w.wellType),
        w.source_system = 'DDR',
        w.source_object = row.source_object,
        w.source_key = row.source_key,
        w.source_wellcode = row.source_wellcode,
        w.load_batch_id = row.load_batch_id,
        w.loaded_at = datetime(),
        w.provenance_status = row.provenance_status
    """
    total = 0
    quarantined: list[dict] = []
    with driver.session() as session:
        for chunk in pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str):
            rows: list[dict] = []
            for index, row in chunk.iterrows():
                wellcode, source_wellcode = _extract_wellcode(
                    row, allow_legacy_export=allow_legacy_export
                )
                source_key = _pick_text(row, "BaseFormId", "BaseForm.Id", "SourceKey")
                if not wellcode or (not source_key and not allow_legacy_export):
                    quarantined.append(
                        {
                            "row_index": int(index),
                            "reason": "invalid_wellcode" if not wellcode else "missing_baseform_id",
                            "WellCode": source_wellcode,
                        }
                    )
                    continue
                rows.append(
                    {
                        "wellcode": wellcode,
                        "source_wellcode": source_wellcode,
                        "source_key": source_key or None,
                        "source_object": _pick_text(row, "SourceObject")
                        or "Drilling2 corrected OIL AI well view",
                        "rig": _pick_text(row, "Rig", "RigName") or None,
                        "contractor": _pick_text(row, "Contractor", "ContractorName") or None,
                        "area": _pick_text(row, "Area", "AreaName") or None,
                        "location": _pick_text(row, "Location") or None,
                        "well_type": _pick_text(row, "WellType") or None,
                        "load_batch_id": load_batch_id,
                        "provenance_status": "source_complete" if source_key else "partial_legacy",
                    }
                )
            if rows:
                session.run(cypher, rows=rows)
                total += len(rows)
    _write_quarantine(import_dir, "wells", quarantined, load_batch_id)
    logger.info("Loaded %s source wells", total)
    return total


def load_remarks_lookup(
    import_dir: Path,
    *,
    allow_legacy_export: bool = False,
    load_batch_id: str | None = None,
) -> dict[tuple[str, str], dict]:
    remarks_path = import_dir / "remarks_summary.csv"
    if not remarks_path.exists():
        if not allow_legacy_export:
            raise FileNotFoundError(f"Missing finalized contract file {remarks_path}")
        logger.warning("No remarks_summary.csv — DailyReport nodes will have empty summaries")
        return {}

    df = pd.read_csv(remarks_path, on_bad_lines="skip", dtype=str).fillna("")
    lookup: dict[tuple[str, str], dict] = {}
    quarantined: list[dict] = []
    for index, row in df.iterrows():
        wellcode, source_wellcode = _extract_wellcode(
            row, allow_legacy_export=allow_legacy_export
        )
        contract_date = _contract_date(row, allow_legacy_export=allow_legacy_export)
        source_key = _pick_text(row, "SourceKey", "source_key")
        if not wellcode or not contract_date.accepted or (not source_key and not allow_legacy_export):
            quarantined.append(
                {
                    "row_index": int(index),
                    "reason": (
                        "invalid_wellcode"
                        if not wellcode
                        else contract_date.rejection_reason or "missing_source_key"
                    ),
                    "WellCode": source_wellcode,
                    "GregorianDate": contract_date.gregorian_date,
                }
            )
            continue
        date = contract_date.gregorian_date
        daily_report = _pick_text(row, "DailyReport", "dailyReport", "Description")
        summary = _pick_text(row, "Summary", "summary") or daily_report
        lookup[(wellcode, date)] = {
            "summary": summary,
            "dailyReport": daily_report,
            "source_wellcode": source_wellcode,
            "source_key": source_key or None,
            "source_date": contract_date.source_date,
            "source_calendar": contract_date.source_calendar,
            "date_quality_status": contract_date.date_quality_status,
            "source_object": _pick_text(row, "SourceObject") or "DailyRemarks",
            "provenance_status": "source_complete" if source_key else "partial_legacy",
        }
    _write_quarantine(
        import_dir,
        "remarks_summary",
        quarantined,
        load_batch_id or _new_load_batch_id(),
    )
    logger.info("Loaded %s remark rows", len(lookup))
    return lookup


def load_summaries_lookup(import_dir: Path) -> dict[tuple[str, str], str]:
    """Backward-compatible summary lookup for callers that only need summaries."""
    return {
        key: value.get("summary", "")
        for key, value in load_remarks_lookup(import_dir, allow_legacy_export=True).items()
    }


OPERATION_BLOCK_CYPHER = """
UNWIND $rows AS row
MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
MERGE (op:OperationBlock {id: row.id})
ON CREATE SET op.created_by_write_id = row.write_id
SET op.block_index = row.block_index,
    op.block_order = row.block_order,
    op.wellcode = row.wellcode,
    op.date = date(row.date),
    op.source_wellcode = row.source_wellcode,
    op.source_date = row.source_date,
    op.source_calendar = row.source_calendar,
    op.date_quality_status = row.date_quality_status,
    op.section = row.section,
    op.activity_path = row.activity_path,
    op.description = row.description,
    op.source_text = row.source_text,
    op.evidence_text = row.evidence_text,
    op.confidence = row.confidence,
    op.parser_version = row.parser_version,
    op.source_system = row.source_system,
    op.source_table = row.source_table,
    op.source_object = row.source_object,
    op.source_key = row.source_key,
    op.derived_key = row.id,
    op.load_batch_id = row.load_batch_id,
    op.provenance_status = row.provenance_status,
    op.loaded_at = datetime()
MERGE (d)-[:HAS_OPERATION_BLOCK]->(op)
WITH op, row
OPTIONAL MATCH (w:Well {wellcode: row.wellcode})
FOREACH (_ IN CASE WHEN w IS NULL THEN [] ELSE [1] END |
    MERGE (op)-[:ON_WELL]->(w)
)
RETURN count(op) AS matched,
       sum(CASE WHEN op.created_by_write_id = row.write_id THEN 1 ELSE 0 END) AS created
"""


EVENT_CANDIDATE_CYPHER = """
UNWIND $rows AS row
MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
MATCH (op:OperationBlock {id: row.operation_block_id})
MERGE (e:EventCandidate {id: row.id})
ON CREATE SET e.created_by_write_id = row.write_id
SET e.wellcode = row.wellcode,
    e.date = date(row.date),
    e.source_wellcode = row.source_wellcode,
    e.source_date = row.source_date,
    e.source_calendar = row.source_calendar,
    e.date_quality_status = row.date_quality_status,
    e.event_family_candidate = row.event_family_candidate,
    e.event_type_candidate = row.event_type_candidate,
    e.confidence = row.confidence,
    e.matched_terms = row.matched_terms,
    e.matched_rules = row.matched_rules,
    e.rule_version = row.rule_version,
    e.source_text = row.source_text,
    e.evidence_text = row.evidence_text,
    e.is_candidate = true,
    e.canonical_status = 'candidate',
    e.parser_version = row.parser_version,
    e.source_system = row.source_system,
    e.source_table = row.source_table,
    e.source_object = row.source_object,
    e.source_key = row.source_key,
    e.derived_key = row.id,
    e.load_batch_id = row.load_batch_id,
    e.provenance_status = row.provenance_status,
    e.loaded_at = datetime()
MERGE (d)-[:HAS_EVENT_CANDIDATE]->(e)
MERGE (e)-[:EVIDENCED_BY]->(op)
WITH e, row
OPTIONAL MATCH (w:Well {wellcode: row.wellcode})
FOREACH (_ IN CASE WHEN w IS NULL THEN [] ELSE [1] END |
    MERGE (e)-[:ON_WELL]->(w)
)
RETURN count(e) AS matched,
       sum(CASE WHEN e.created_by_write_id = row.write_id THEN 1 ELSE 0 END) AS created
"""


MARK_OPERATION_PARSE_CYPHER = """
UNWIND $rows AS row
MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
SET d.operation_parsed_at = datetime(),
    d.operation_parser_version = $parser_version,
    d.operation_parse_status = row.parse_status,
    d.operation_parse_error = row.parse_error
"""


def write_operation_evidence(session, rows: list[dict], load_batch_id: str) -> dict[str, int]:
    """Idempotently write derived evidence and return restartability metrics."""
    operation_rows: list[dict] = []
    candidate_rows: list[dict] = []
    parse_rows: list[dict] = []
    write_id = f"{load_batch_id}|{uuid.uuid4()}"
    failed = 0
    parsed = 0
    skipped = 0
    for row in rows:
        source_system = row.get("source_system") or SOURCE_SYSTEM
        try:
            blocks = extract_operation_blocks(
                row.get("dailyReport"),
                row["wellcode"],
                row["date"],
                source_wellcode=row.get("source_wellcode"),
                source_date=row.get("source_date"),
            )
        except Exception as exc:  # keep the batch restartable and observable
            failed += 1
            parse_rows.append(
                {
                    "wellcode": row["wellcode"],
                    "date": row["date"],
                    "parse_status": "failed",
                    "parse_error": str(exc)[:1000],
                }
            )
            continue
        if blocks:
            parsed += 1
            parse_status = "parsed"
        else:
            skipped += 1
            parse_status = "skipped_no_blocks"
        parse_rows.append(
            {
                "wellcode": row["wellcode"],
                "date": row["date"],
                "parse_status": parse_status,
                "parse_error": None,
            }
        )
        for block in blocks:
            block["source_system"] = source_system
            block["source_table"] = row.get("daily_report_source_table") or row.get("source_table")
            block["source_object"] = row.get("source_object") or block["source_table"]
            block["source_key"] = row.get("source_key")
            block["source_calendar"] = row.get("source_calendar")
            block["date_quality_status"] = row.get("date_quality_status")
            block["load_batch_id"] = load_batch_id
            block["write_id"] = write_id
            block["provenance_status"] = (
                "derived_from_partial_legacy"
                if row.get("provenance_status") == "partial_legacy"
                else "source_derived"
            )
        candidates = extract_event_candidates(blocks)
        for candidate in candidates:
            candidate["source_system"] = source_system
            candidate["source_table"] = row.get("daily_report_source_table") or row.get("source_table")
            candidate["source_object"] = row.get("source_object") or candidate["source_table"]
            candidate["source_key"] = row.get("source_key")
            candidate["source_calendar"] = row.get("source_calendar")
            candidate["date_quality_status"] = row.get("date_quality_status")
            candidate["load_batch_id"] = load_batch_id
            candidate["write_id"] = write_id
            candidate["provenance_status"] = (
                "derived_from_partial_legacy"
                if row.get("provenance_status") == "partial_legacy"
                else "source_derived"
            )
        operation_rows.extend(blocks)
        candidate_rows.extend(candidates)

    operation_created = 0
    candidate_created = 0
    if operation_rows:
        result = session.run(OPERATION_BLOCK_CYPHER, rows=operation_rows).single()
        operation_created = int(result["created"]) if result else 0
    if candidate_rows:
        result = session.run(EVENT_CANDIDATE_CYPHER, rows=candidate_rows).single()
        candidate_created = int(result["created"]) if result else 0
    if parse_rows:
        session.run(MARK_OPERATION_PARSE_CYPHER, rows=parse_rows, parser_version=PARSER_VERSION)
    return {
        "processed": len(rows),
        "parsed": parsed,
        "skipped": skipped,
        "failed": failed,
        "operation_blocks": len(operation_rows),
        "event_candidates": len(candidate_rows),
        "operation_blocks_created": operation_created,
        "event_candidates_created": candidate_created,
        "duplicates": (len(operation_rows) - operation_created)
        + (len(candidate_rows) - candidate_created),
    }


def load_general_data(
    driver: Driver,
    import_dir: Path,
    batch_size: int,
    load_batch_id: str | None = None,
    *,
    allow_legacy_export: bool = False,
) -> int:
    load_batch_id = load_batch_id or _new_load_batch_id()
    path = import_dir / "general_data.csv"
    if not path.exists():
        raise FileNotFoundError(f"Missing {path}")

    remarks = load_remarks_lookup(
        import_dir,
        allow_legacy_export=allow_legacy_export,
        load_batch_id=load_batch_id,
    )
    reader = pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str)
    total = 0

    cypher = """
    UNWIND $rows AS row
    MATCH (w:Well {wellcode: row.wellcode})
    SET w.source_system = row.source_system,
        w.source_object = coalesce(w.source_object, row.well_source_object),
        w.source_wellcode = coalesce(w.source_wellcode, row.source_wellcode),
        w.load_batch_id = row.load_batch_id,
        w.loaded_at = datetime()
    MERGE (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
    SET d.fromPoint = row.fromPoint,
        d.toPoint = row.toPoint,
        d.morningDepth = row.morningDepth,
        d.dailyReport = CASE WHEN coalesce(row.dailyReport, '') = '' THEN coalesce(d.dailyReport, '') ELSE row.dailyReport END,
        d.summary = CASE WHEN coalesce(row.summary, '') = '' THEN coalesce(d.summary, '') ELSE row.summary END,
        d.needsEmbedding = CASE WHEN d.embedding IS NULL AND coalesce(row.summary, '') <> '' THEN true ELSE coalesce(d.needsEmbedding, false) END,
        d.source_system = row.source_system,
        d.source_table = row.daily_report_source_table,
        d.source_object = row.source_object,
        d.source_key = row.source_key,
        d.source_wellcode = row.source_wellcode,
        d.source_date = row.source_date,
        d.source_calendar = row.source_calendar,
        d.date_quality_status = row.date_quality_status,
        d.load_batch_id = row.load_batch_id,
        d.provenance_status = row.provenance_status,
        d.loaded_at = datetime()
    MERGE (w)-[:HAS_DAILY_REPORT]->(d)
    """

    quarantined: list[dict] = []
    with driver.session() as session:
        for chunk in reader:
            rows = []
            for index, row in chunk.iterrows():
                wellcode, source_wellcode = _extract_wellcode(
                    row, allow_legacy_export=allow_legacy_export
                )
                contract_date = _contract_date(row, allow_legacy_export=allow_legacy_export)
                source_key = _pick_text(row, "SourceKey", "source_key")
                if (
                    not wellcode
                    or not contract_date.accepted
                    or (not source_key and not allow_legacy_export)
                ):
                    quarantined.append(
                        {
                            "row_index": int(index),
                            "reason": (
                                "invalid_wellcode"
                                if not wellcode
                                else contract_date.rejection_reason or "missing_source_key"
                            ),
                            "WellCode": source_wellcode,
                            "GregorianDate": contract_date.gregorian_date,
                        }
                    )
                    continue
                date = contract_date.gregorian_date
                remark = remarks.get((wellcode, date), {})
                daily_report = (
                    _pick_text(row, "DailyReport", "dailyReport", "Description")
                    or remark.get("dailyReport", "")
                )
                summary = _pick_text(row, "Summary", "summary") or remark.get("summary", "") or daily_report
                rows.append({
                    "wellcode": wellcode,
                    "date": date,
                    "fromPoint": _float_or_none(row.get("FromPoint")),
                    "toPoint": _float_or_none(row.get("ToPoint")),
                    "morningDepth": _float_or_none(row.get("MorningDepth")),
                    "dailyReport": daily_report,
                    "summary": summary,
                    "source_system": SOURCE_SYSTEM,
                    "source_table": "DailyGeneralData",
                    "daily_report_source_table": "DailyRemarks" if remark else "DailyGeneralData",
                    "source_object": remark.get("source_object")
                    or _pick_text(row, "SourceObject")
                    or "DailyGeneralData",
                    "well_source_object": "Drilling2 corrected OIL AI well view",
                    "source_key": remark.get("source_key") or source_key or None,
                    "source_wellcode": source_wellcode or wellcode,
                    "source_date": remark.get("source_date") or contract_date.source_date,
                    "source_calendar": remark.get("source_calendar") or contract_date.source_calendar,
                    "date_quality_status": remark.get("date_quality_status")
                    or contract_date.date_quality_status,
                    "provenance_status": remark.get("provenance_status")
                    or ("source_complete" if source_key else "partial_legacy"),
                    "load_batch_id": load_batch_id,
                })
            if rows:
                session.run(cypher, rows=rows)
                evidence = write_operation_evidence(session, rows, load_batch_id)
                total += len(rows)
                if evidence["operation_blocks"] or evidence["event_candidates"]:
                    logger.info(
                        "Loaded %s daily report rows (%s operation blocks, %s event candidates)...",
                        total,
                        evidence["operation_blocks"],
                        evidence["event_candidates"],
                    )
                else:
                    logger.info("Loaded %s daily report rows...", total)
    _write_quarantine(import_dir, "general_data", quarantined, load_batch_id)
    return total


def load_mud_data(
    driver: Driver,
    import_dir: Path,
    batch_size: int,
    load_batch_id: str | None = None,
    *,
    allow_legacy_export: bool = False,
) -> int:
    load_batch_id = load_batch_id or _new_load_batch_id()
    path = import_dir / "mud.csv"
    if not path.exists():
        logger.warning("No mud.csv — skipping mud properties")
        return 0

    reader = pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str)
    total = 0
    cypher = """
    UNWIND $rows AS row
    MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
    MERGE (m:MudProperties {wellcode: row.wellcode, date: date(row.date)})
    SET m.mudTypeName = row.mudTypeName,
        m.minWeight = row.minWeight,
        m.maxWeight = row.maxWeight,
        m.viscosity = row.viscosity,
        m.source_system = row.source_system,
        m.source_table = row.source_table,
        m.source_object = row.source_object,
        m.source_key = row.source_key,
        m.source_wellcode = row.source_wellcode,
        m.source_date = row.source_date,
        m.source_calendar = row.source_calendar,
        m.date_quality_status = row.date_quality_status,
        m.load_batch_id = row.load_batch_id,
        m.provenance_status = row.provenance_status,
        m.loaded_at = datetime()
    MERGE (d)-[:USED_MUD]->(m)
    """

    quarantined: list[dict] = []
    with driver.session() as session:
        for chunk in reader:
            rows = []
            for index, row in chunk.iterrows():
                wellcode, source_wellcode = _extract_wellcode(
                    row, allow_legacy_export=allow_legacy_export
                )
                contract_date = _contract_date(row, allow_legacy_export=allow_legacy_export)
                source_key = _pick_text(row, "SourceKey", "source_key")
                if (
                    not wellcode
                    or not contract_date.accepted
                    or (not source_key and not allow_legacy_export)
                ):
                    quarantined.append(
                        {
                            "row_index": int(index),
                            "reason": "invalid_wellcode"
                            if not wellcode
                            else contract_date.rejection_reason or "missing_source_key",
                            "WellCode": source_wellcode,
                            "GregorianDate": contract_date.gregorian_date,
                        }
                    )
                    continue
                rows.append({
                    "wellcode": wellcode,
                    "date": contract_date.gregorian_date,
                    "mudTypeName": str(row.get("MudTypeName", "")).strip(),
                    "minWeight": _float_or_none(row.get("MinWeight")),
                    "maxWeight": _float_or_none(row.get("MaxWeight")),
                    "viscosity": _float_or_none(row.get("Viscosity")),
                    "source_system": SOURCE_SYSTEM,
                    "source_table": "MudProperties",
                    "source_object": _pick_text(row, "SourceObject") or "MudProperties",
                    "source_key": source_key or None,
                    "source_wellcode": source_wellcode or wellcode,
                    "source_date": contract_date.source_date,
                    "source_calendar": contract_date.source_calendar,
                    "date_quality_status": contract_date.date_quality_status,
                    "provenance_status": "source_complete" if source_key else "partial_legacy",
                    "load_batch_id": load_batch_id,
                })
            if rows:
                session.run(cypher, rows=rows)
                total += len(rows)
    _write_quarantine(import_dir, "mud", quarantined, load_batch_id)
    logger.info("Linked %s mud property records", total)
    return total


def load_bit_type_lookup(driver: Driver, import_dir: Path, batch_size: int, load_batch_id: str | None = None) -> int:
    load_batch_id = load_batch_id or _new_load_batch_id()
    path = import_dir / "bit_types.csv"
    if not path.exists():
        logger.warning(
            "No bit_types.csv — export BitTypes from your RDBMS so queries return names instead of codes"
        )
        return 0

    reader = pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str)
    total = 0
    cypher = """
    UNWIND $rows AS row
    MERGE (t:BitType {code: row.code})
    SET t.bitName = row.bitName,
        t.description = row.description,
        t.bitType = row.bitType,
        t.source_system = row.source_system,
        t.source_table = row.source_table,
        t.source_key = row.source_key,
        t.load_batch_id = row.load_batch_id,
        t.loaded_at = datetime()
    """

    with driver.session() as session:
        for chunk in reader:
            rows = []
            for _, row in chunk.iterrows():
                code = pick_csv_field(row, "BitTypeCode", "bitTypeCode", "Code", "code")
                if not code:
                    continue
                rows.append({
                    "code": code,
                    "bitName": pick_csv_field(row, "BitName", "bitName", "Name"),
                    "description": pick_csv_field(row, "Description", "description", "Desc"),
                    "bitType": pick_csv_field(row, "BitType", "bitType", "Type"),
                    "source_system": SOURCE_SYSTEM,
                    "source_table": "BitTypes",
                    "source_key": code,
                    "load_batch_id": load_batch_id,
                })
            if rows:
                session.run(cypher, rows=rows)
                total += len(rows)

    logger.info("Loaded %s bit type lookup records", total)
    return total


def denormalize_bit_names(driver: Driver) -> None:
    """Copy BitType lookup labels onto BitRecord nodes for faster reads."""
    with driver.session() as session:
        session.run(
            """
            MATCH (b:BitRecord)
            MATCH (t:BitType {code: b.BitTypeCode})
            SET b.bitName = coalesce(t.bitName, b.bitName),
                b.description = coalesce(t.description, b.description),
                b.bitType = coalesce(t.bitType, b.bitType)
            """
        )
    logger.info("Denormalized bit names onto BitRecord nodes")


def load_bit_data(
    driver: Driver,
    import_dir: Path,
    batch_size: int,
    load_batch_id: str | None = None,
    *,
    allow_legacy_export: bool = False,
) -> int:
    load_batch_id = load_batch_id or _new_load_batch_id()
    path = import_dir / "bit.csv"
    if not path.exists():
        logger.warning("No bit.csv — skipping bit records")
        return 0

    reader = pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str)
    total = 0
    cypher = """
    UNWIND $rows AS row
    MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
    MERGE (b:BitRecord {wellcode: row.wellcode, date: date(row.date), BitTypeCode: row.bitTypeCode})
    SET b.BitSizeCode = row.bitSizeCode,
        b.FromPoint = row.fromPoint,
        b.ToPoint = row.toPoint,
        b.BitHour = row.bitHour,
        b.MinRPM = row.minRPM,
        b.MaxRPM = row.maxRPM,
        b.BitNo = row.bitNo,
        b.bitName = coalesce(row.bitName, b.bitName),
        b.description = coalesce(row.description, b.description),
        b.bitType = coalesce(row.bitType, b.bitType),
        b.source_system = row.source_system,
        b.source_table = row.source_table,
        b.source_object = row.source_object,
        b.source_key = row.source_key,
        b.source_wellcode = row.source_wellcode,
        b.source_date = row.source_date,
        b.source_calendar = row.source_calendar,
        b.date_quality_status = row.date_quality_status,
        b.load_batch_id = row.load_batch_id,
        b.provenance_status = row.provenance_status,
        b.loaded_at = datetime()
    MERGE (d)-[:USED_BIT]->(b)
    """

    quarantined: list[dict] = []
    with driver.session() as session:
        for chunk in reader:
            rows = []
            for index, row in chunk.iterrows():
                wellcode, source_wellcode = _extract_wellcode(
                    row, allow_legacy_export=allow_legacy_export
                )
                contract_date = _contract_date(row, allow_legacy_export=allow_legacy_export)
                source_key = _pick_text(row, "SourceKey", "source_key")
                if (
                    not wellcode
                    or not contract_date.accepted
                    or (not source_key and not allow_legacy_export)
                ):
                    quarantined.append(
                        {
                            "row_index": int(index),
                            "reason": "invalid_wellcode"
                            if not wellcode
                            else contract_date.rejection_reason or "missing_source_key",
                            "WellCode": source_wellcode,
                            "GregorianDate": contract_date.gregorian_date,
                        }
                    )
                    continue
                bit_type_code = str(row.get("BitTypeCode", "")).strip()
                bit_no = str(row.get("BitNo", "")).strip()
                order_id = str(row.get("OrderId", "")).strip()
                rows.append({
                    "wellcode": wellcode,
                    "date": contract_date.gregorian_date,
                    "bitTypeCode": bit_type_code,
                    "bitSizeCode": str(row.get("BitSizeCode", "")).strip(),
                    "fromPoint": str(row.get("FromPoint", "")).strip(),
                    "toPoint": str(row.get("ToPoint", "")).strip(),
                    "bitHour": str(row.get("BitHour", "")).strip(),
                    "minRPM": str(row.get("MinRPM", "")).strip(),
                    "maxRPM": str(row.get("MaxRPM", "")).strip(),
                    "bitNo": bit_no,
                    "bitName": pick_csv_field(row, "BitName", "bitName"),
                    "description": pick_csv_field(row, "Description", "description"),
                    "bitType": pick_csv_field(row, "BitType", "bitType"),
                    "source_system": SOURCE_SYSTEM,
                    "source_table": "BitRecords",
                    "source_object": _pick_text(row, "SourceObject") or "BitRecords",
                    "source_key": source_key or None,
                    "source_wellcode": source_wellcode or wellcode,
                    "source_date": contract_date.source_date,
                    "source_calendar": contract_date.source_calendar,
                    "date_quality_status": contract_date.date_quality_status,
                    "provenance_status": "source_complete" if source_key else "partial_legacy",
                    "load_batch_id": load_batch_id,
                })
            if rows:
                session.run(cypher, rows=rows)
                total += len(rows)
    _write_quarantine(import_dir, "bit", quarantined, load_batch_id)
    logger.info("Linked %s bit records", total)
    return total


def load_formation_data(
    driver: Driver,
    import_dir: Path,
    batch_size: int,
    load_batch_id: str | None = None,
    *,
    allow_legacy_export: bool = False,
) -> int:
    """Import source formation/lithology evidence without unit/datum conversion."""
    load_batch_id = load_batch_id or _new_load_batch_id()
    path = import_dir / "formation.csv"
    if not path.exists():
        if allow_legacy_export:
            logger.warning("No formation.csv in reviewed legacy export; skipping")
            return 0
        raise FileNotFoundError(f"Missing finalized contract file {path}")

    cypher = """
    UNWIND $rows AS row
    MATCH (w:Well {wellcode: row.wellcode})
    MERGE (f:Formation {source_system: 'DDR', source_key: row.source_key})
    SET f.recordId = coalesce(f.recordId, row.source_key),
        f.date = date(row.date),
        f.formation_source_id = row.formation_source_id,
        f.formationCode = row.formation_code,
        f.formationName = row.formation_name,
        f.lithology_source_id = row.lithology_source_id,
        f.lithology = row.lithology_name,
        f.depthPoint = row.depth_value,
        f.source_depth_value = row.depth_value,
        f.depth_unit = row.depth_unit,
        f.depth_datum = row.depth_datum,
        f.source_object = row.source_object,
        f.source_wellcode = row.source_wellcode,
        f.source_date = row.source_date,
        f.source_calendar = row.source_calendar,
        f.date_quality_status = row.date_quality_status,
        f.load_batch_id = row.load_batch_id,
        f.loaded_at = datetime(),
        f.provenance_status = 'source_complete'
    MERGE (f)-[:PENETRATED_IN]->(w)
    WITH f, row
    OPTIONAL MATCH (d:DailyReport {wellcode: row.wellcode, date: date(row.date)})
    FOREACH (_ IN CASE WHEN d IS NULL THEN [] ELSE [1] END |
        MERGE (d)-[:IN_FORMATION]->(f)
    )
    RETURN count(DISTINCT f) AS matched
    """

    with driver.session() as session:
        existing_wells = {
            row["wellcode"]
            for row in session.run(
                "MATCH (w:Well) WHERE coalesce(w.excluded_from_crosswalk,false)=false "
                "RETURN w.wellcode AS wellcode"
            )
        }

    total = 0
    quarantined: list[dict] = []
    with driver.session() as session:
        for chunk in pd.read_csv(path, chunksize=batch_size, on_bad_lines="skip", dtype=str):
            rows: list[dict] = []
            for index, row in chunk.iterrows():
                wellcode, source_wellcode = _extract_wellcode(
                    row, allow_legacy_export=allow_legacy_export
                )
                contract_date = _contract_date(row, allow_legacy_export=allow_legacy_export)
                source_key = _pick_text(row, "SourceKey", "source_key")
                formation_source_id = _pick_text(row, "FormationSourceId")
                formation_name = _pick_text(row, "FormationName")
                depth_unit = _pick_text(row, "DepthUnit")
                depth_datum = _pick_text(row, "DepthDatum")
                depth_value = _float_or_none(
                    row.get("DepthValue")
                    if row.get("DepthValue") is not None
                    else row.get("DepthPoint")
                )
                rejection = None
                if not wellcode:
                    rejection = "invalid_wellcode"
                elif wellcode not in existing_wells:
                    rejection = "well_not_found_no_stub_created"
                elif not contract_date.accepted:
                    rejection = contract_date.rejection_reason
                elif not source_key:
                    rejection = "missing_source_key"
                elif not formation_source_id or not formation_name:
                    rejection = "missing_formation_source_identity"
                elif depth_value is None:
                    rejection = "missing_or_invalid_depth_value"
                elif not depth_unit or not depth_datum:
                    rejection = "missing_depth_unit_or_datum"
                if rejection:
                    quarantined.append(
                        {
                            "row_index": int(index),
                            "reason": rejection,
                            "WellCode": source_wellcode,
                            "SourceKey": source_key,
                            "GregorianDate": contract_date.gregorian_date,
                        }
                    )
                    continue
                rows.append(
                    {
                        "wellcode": wellcode,
                        "date": contract_date.gregorian_date,
                        "source_key": source_key,
                        "source_object": _pick_text(row, "SourceObject")
                        or "Drilling2 formation/lithology OIL AI view",
                        "source_wellcode": source_wellcode,
                        "source_date": contract_date.source_date,
                        "source_calendar": contract_date.source_calendar,
                        "date_quality_status": contract_date.date_quality_status,
                        "formation_source_id": formation_source_id,
                        "formation_code": _pick_text(row, "FormationCode") or None,
                        "formation_name": formation_name,
                        "lithology_source_id": _pick_text(row, "LithologySourceId") or None,
                        "lithology_name": _pick_text(row, "LithologyName") or None,
                        "depth_value": depth_value,
                        "depth_unit": depth_unit,
                        "depth_datum": depth_datum,
                        "load_batch_id": load_batch_id,
                    }
                )
            if rows:
                result = session.run(cypher, rows=rows).single()
                total += int(result["matched"]) if result else 0

    _write_quarantine(import_dir, "formation", quarantined, load_batch_id)
    logger.info("Linked %s formation/lithology source records", total)
    return total


def link_next_day_reports(driver: Driver) -> None:
    cypher = """
    MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
    WITH w, d ORDER BY d.date
    WITH w, collect(d) AS reports
    UNWIND range(0, size(reports) - 2) AS i
    WITH reports[i] AS current, reports[i + 1] AS next
    MERGE (current)-[:NEXT_DAY]->(next)
    """
    with driver.session() as session:
        session.run(cypher)
    logger.info("Linked NEXT_DAY relationships between consecutive reports")


def repair_bit_relationships(driver: Driver) -> int:
    """Fix USED_BIT edges that incorrectly point at DailyReport instead of BitRecord."""
    with driver.session() as session:
        deleted = session.run(
            """
            MATCH (dr:DailyReport)-[r:USED_BIT]->(target)
            WHERE NOT target:BitRecord
            DELETE r
            RETURN count(r) AS deleted
            """
        ).single()
        deleted_count = int(deleted["deleted"]) if deleted else 0

        linked = session.run(
            """
            MATCH (b:BitRecord)
            MATCH (d:DailyReport {wellcode: b.wellcode, date: b.date})
            MERGE (d)-[:USED_BIT]->(b)
            RETURN count(*) AS linked
            """
        ).single()
        linked_count = int(linked["linked"]) if linked else 0

    logger.info(
        "Repaired bit links — removed %s bad USED_BIT edges, linked %s BitRecord nodes",
        deleted_count,
        linked_count,
    )
    return linked_count


def derive_well_dates(driver: Driver) -> None:
    cypher = """
    MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d:DailyReport)
    WITH w, min(d.date) AS startDate, max(d.date) AS endDate
    SET w.startDate = startDate, w.endDate = endDate
    """
    with driver.session() as session:
        session.run(cypher)
    logger.info("Derived Well startDate/endDate from daily reports")


def run_load(
    import_dir: Path = DEFAULT_IMPORT_DIR,
    batch_size: int = BATCH_SIZE,
    *,
    allow_legacy_export: bool = False,
) -> None:
    get_settings()
    manifest = validate_export_manifest(import_dir, allow_legacy=allow_legacy_export)
    driver = get_driver()
    require_legacy_target(driver)
    load_batch_id = _new_load_batch_id()
    logger.info(
        "Starting graph load batch %s (contract=%s)",
        load_batch_id,
        manifest.get("contract_version"),
    )
    setup_schema(driver)
    load_wells(
        driver,
        import_dir,
        batch_size,
        load_batch_id,
        allow_legacy_export=allow_legacy_export,
    )
    reports = load_general_data(
        driver,
        import_dir,
        batch_size,
        load_batch_id,
        allow_legacy_export=allow_legacy_export,
    )
    load_mud_data(
        driver,
        import_dir,
        batch_size,
        load_batch_id,
        allow_legacy_export=allow_legacy_export,
    )
    load_bit_type_lookup(driver, import_dir, batch_size, load_batch_id)
    load_bit_data(
        driver,
        import_dir,
        batch_size,
        load_batch_id,
        allow_legacy_export=allow_legacy_export,
    )
    load_formation_data(
        driver,
        import_dir,
        batch_size,
        load_batch_id,
        allow_legacy_export=allow_legacy_export,
    )
    denormalize_bit_names(driver)
    repair_bit_relationships(driver)
    link_next_day_reports(driver)
    derive_well_dates(driver)
    logger.info("Graph load complete — %s daily reports", reports)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load relational CSV exports into Neo4j graph")
    parser.add_argument("--import-dir", type=Path, default=DEFAULT_IMPORT_DIR)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument(
        "--allow-legacy-export",
        action="store_true",
        help="Explicitly ingest a reviewed unversioned legacy export with dates marked unverified",
    )
    args = parser.parse_args()
    run_load(args.import_dir, args.batch_size, allow_legacy_export=args.allow_legacy_export)


if __name__ == "__main__":
    main()
