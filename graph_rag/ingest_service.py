"""Ingest user-submitted wells and daily reports into Neo4j."""

from __future__ import annotations

import logging
from typing import List

from graph_rag.config import get_settings
from graph_rag.embeddings import get_embedding_model
from graph_rag.ingest_models import (
    BatchIngestRequest,
    DailyReportInput,
    IngestResult,
    IngestSubmission,
    WellInput,
)
from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import normalize_wellcode
from pipeline.load_graph import setup_schema

logger = logging.getLogger(__name__)


def _dataset_tag(override: str | None = None) -> str:
    if override:
        return override.strip()
    from graph_rag.request_context import get_request_dataset

    ctx = get_request_dataset()
    if ctx:
        return ctx
    return (get_settings().graph_dataset or "submitted").strip()


def _upsert_well(session, well: WellInput, dataset: str) -> None:
    session.run(
        """
        MERGE (w:Well {wellcode: $wellcode})
        SET w.rig = coalesce($rig, w.rig),
            w.contractor = coalesce($contractor, w.contractor),
            w.area = coalesce($area, w.area),
            w.location = coalesce($location, w.location),
            w.wellType = coalesce($wellType, w.wellType),
            w.xutm = coalesce($xutm, w.xutm),
            w.yutm = coalesce($yutm, w.yutm),
            w.dataset = $dataset,
            w.source = 'user_submission',
            w.source_system = 'user_submission',
            w.source_object = 'Graph RAG ingest API',
            w.source_key = $wellcode,
            w.source_wellcode = $wellcode,
            w.load_batch_id = 'user_submission',
            w.loaded_at = datetime(),
            w.provenance_status = 'source_complete'
        // Build the dimension nodes + relationships so the graph matches the schema
        FOREACH (_ IN CASE WHEN $area IS NOT NULL AND $area <> '' THEN [1] ELSE [] END |
            MERGE (a:Area {name: $area}) ON CREATE SET a.dataset = $dataset
            MERGE (w)-[:LOCATED_IN]->(a)
        )
        FOREACH (_ IN CASE WHEN $rig IS NOT NULL AND $rig <> '' THEN [1] ELSE [] END |
            MERGE (rg:Rig {rigId: $rig}) ON CREATE SET rg.dataset = $dataset
            MERGE (w)-[:DRILLED_BY]->(rg)
        )
        FOREACH (_ IN CASE WHEN $contractor IS NOT NULL AND $contractor <> '' THEN [1] ELSE [] END |
            MERGE (c:Contractor {name: $contractor}) ON CREATE SET c.dataset = $dataset
            MERGE (w)-[:CONTRACTED_TO]->(c)
        )
        """,
        wellcode=well.wellcode,
        rig=well.rig,
        contractor=well.contractor,
        area=well.area,
        location=well.location,
        wellType=well.well_type,
        xutm=well.xutm,
        yutm=well.yutm,
        dataset=dataset,
    )


def _upsert_report(session, report: DailyReportInput, dataset: str) -> None:
    session.run(
        """
        MERGE (w:Well {wellcode: $wellcode})
        MERGE (d:DailyReport {wellcode: $wellcode, date: date($date)})
        SET d.summary = $summary,
            d.fromPoint = $fromPoint,
            d.toPoint = $toPoint,
            d.morningDepth = $morningDepth,
            d.dataset = $dataset,
            d.source = 'user_submission',
            d.source_system = 'user_submission',
            d.source_object = 'Graph RAG ingest API',
            d.source_key = $wellcode + '|' + $date,
            d.source_wellcode = $wellcode,
            d.source_date = $date,
            d.source_calendar = 'Gregorian',
            d.date_quality_status = 'valid',
            d.load_batch_id = 'user_submission',
            d.loaded_at = datetime(),
            d.provenance_status = 'source_complete',
            d.needsEmbedding = CASE
                WHEN coalesce($summary, '') <> '' THEN true
                ELSE coalesce(d.needsEmbedding, false)
            END
        MERGE (w)-[:HAS_DAILY_REPORT]->(d)
        """,
        wellcode=report.wellcode,
        date=report.date,
        summary=report.summary.strip(),
        fromPoint=report.from_point,
        toPoint=report.to_point,
        morningDepth=report.morning_depth,
        dataset=dataset,
    )

    if report.mud_type_name:
        session.run(
            """
            MATCH (d:DailyReport {wellcode: $wellcode, date: date($date)})
            MERGE (m:MudProperties {wellcode: $wellcode, date: date($date)})
            SET m.mudTypeName = $mudTypeName,
                m.minWeight = $minWeight,
                m.maxWeight = $maxWeight,
                m.dataset = $dataset
            MERGE (d)-[:USED_MUD]->(m)
            """,
            wellcode=report.wellcode,
            date=report.date,
            mudTypeName=report.mud_type_name,
            minWeight=report.mud_min_weight,
            maxWeight=report.mud_max_weight,
            dataset=dataset,
        )

    bit_label = report.bit_type or report.bit_type_code
    if bit_label:
        session.run(
            """
            MATCH (d:DailyReport {wellcode: $wellcode, date: date($date)})
            MERGE (b:BitRecord {
                wellcode: $wellcode,
                date: date($date),
                BitTypeCode: coalesce($bitTypeCode, $bitType, 'unknown')
            })
            SET b.bitType = $bitType,
                b.bitName = $bitType,
                b.dataset = $dataset
            MERGE (d)-[:USED_BIT]->(b)
            """,
            wellcode=report.wellcode,
            date=report.date,
            bitType=report.bit_type or report.bit_type_code,
            bitTypeCode=report.bit_type_code or report.bit_type or "unknown",
            dataset=dataset,
        )


def embed_report(wellcode: str, date: str, summary: str) -> bool:
    summary = (summary or "").strip()
    if not summary:
        return False
    model = get_embedding_model()
    embedding = model.encode(summary).tolist()
    with get_driver().session() as session:
        session.run(
            """
            MATCH (d:DailyReport {wellcode: $wellcode, date: date($date)})
            SET d.embedding = $embedding,
                d.needsEmbedding = false,
                d.embeddedAt = datetime()
            """,
            wellcode=wellcode,
            date=date,
            embedding=embedding,
        )
    return True


def _derive_well_dates(session, wellcode: str) -> None:
    session.run(
        """
        MATCH (w:Well {wellcode: $wellcode})-[:HAS_DAILY_REPORT]->(d:DailyReport)
        WITH w, min(d.date) AS startDate, max(d.date) AS endDate
        SET w.startDate = startDate, w.endDate = endDate
        """,
        wellcode=wellcode,
    )


def ingest_submission(submission: IngestSubmission, dataset_override: str | None = None) -> IngestResult:
    if submission.report.wellcode != submission.well.wellcode:
        raise ValueError("report.wellcode must match well.wellcode")

    dataset = _dataset_tag(dataset_override)
    driver = get_driver()
    setup_schema(driver)

    with driver.session() as session:
        _upsert_well(session, submission.well, dataset)
        _upsert_report(session, submission.report, dataset)
        _derive_well_dates(session, submission.well.wellcode)

    embeddings = 0
    if submission.generate_embedding:
        if embed_report(
            submission.report.wellcode,
            submission.report.date,
            submission.report.summary,
        ):
            embeddings = 1

    logger.info("Ingested report %s %s (dataset=%s)", submission.well.wellcode, submission.report.date, dataset)
    return IngestResult(
        wellcode=submission.well.wellcode,
        reports_ingested=1,
        embeddings_generated=embeddings,
        dataset=dataset,
        message="Report saved and searchable after embedding.",
    )


def ingest_batch(request: BatchIngestRequest, dataset_override: str | None = None) -> IngestResult:
    dataset = _dataset_tag(dataset_override)
    driver = get_driver()
    setup_schema(driver)

    with driver.session() as session:
        _upsert_well(session, request.well, dataset)
        for report in request.reports:
            _upsert_report(session, report, dataset)
        _derive_well_dates(session, request.well.wellcode)

    embeddings = 0
    if request.generate_embeddings:
        for report in request.reports:
            if embed_report(report.wellcode, report.date, report.summary):
                embeddings += 1

    return IngestResult(
        wellcode=request.well.wellcode,
        reports_ingested=len(request.reports),
        embeddings_generated=embeddings,
        dataset=dataset,
        message=f"Ingested {len(request.reports)} reports.",
    )


def ingest_reports_for_well(well: WellInput, reports: List[DailyReportInput], generate_embeddings: bool = True) -> IngestResult:
    return ingest_batch(
        BatchIngestRequest(well=well, reports=reports, generate_embeddings=generate_embeddings)
    )


_ENTITY_CYPHER: dict = {
    "mud": """
        UNWIND $rows AS r
        MERGE (w:Well {wellcode: r.wellcode})
          ON CREATE SET w.dataset = $ds, w.source = 'user_submission'
        MERGE (d:DailyReport {wellcode: r.wellcode, date: date(r.date)})
          ON CREATE SET d.dataset = $ds, d.source = 'user_submission'
        MERGE (m:MudProperties {wellcode: r.wellcode, date: date(r.date)})
        SET m.mudTypeName = r.mudTypeName, m.minWeight = r.minWeight,
            m.maxWeight = r.maxWeight, m.viscosity = r.viscosity, m.dataset = $ds
        MERGE (w)-[:HAS_DAILY_REPORT]->(d)
        MERGE (d)-[:USED_MUD]->(m)
    """,
    "bits": """
        UNWIND $rows AS r
        MERGE (w:Well {wellcode: r.wellcode})
          ON CREATE SET w.dataset = $ds, w.source = 'user_submission'
        MERGE (d:DailyReport {wellcode: r.wellcode, date: date(r.date)})
          ON CREATE SET d.dataset = $ds, d.source = 'user_submission'
        MERGE (b:BitRecord {wellcode: r.wellcode, date: date(r.date),
                            BitTypeCode: coalesce(r.BitTypeCode, 'unknown')})
        SET b.bitName = r.bitName, b.bitType = r.bitType,
            b.BitSizeCode = r.BitSizeCode, b.FromPoint = r.fromPoint,
            b.ToPoint = r.toPoint, b.dataset = $ds
        MERGE (w)-[:HAS_DAILY_REPORT]->(d)
        MERGE (d)-[:USED_BIT]->(b)
        FOREACH (_ IN CASE WHEN r.BitTypeCode IS NOT NULL AND r.BitTypeCode <> '' THEN [1] ELSE [] END |
            MERGE (t:BitType {code: r.BitTypeCode}) ON CREATE SET t.dataset = $ds
            SET t.bitName = coalesce(r.bitName, t.bitName), t.bitType = coalesce(r.bitType, t.bitType)
        )
    """,
    "bittypes": """
        UNWIND $rows AS r
        MERGE (t:BitType {code: r.code})
        SET t.bitName = r.bitName, t.description = r.description,
            t.bitType = r.bitType, t.dataset = $ds
    """,
    "rigs": """
        UNWIND $rows AS r
        MERGE (rg:Rig {rigId: r.rigId}) SET rg.dataset = $ds
    """,
    "contractors": """
        UNWIND $rows AS r
        MERGE (c:Contractor {name: r.name})
        SET c.companyName = r.companyName, c.dataset = $ds
    """,
    "areas": """
        UNWIND $rows AS r
        MERGE (a:Area {name: r.name}) SET a.dataset = $ds
    """,
    "formations": """
        UNWIND $rows AS r
        MATCH (w:Well {wellcode: r.wellcode})
        MERGE (f:Formation {recordId: r.recordId})
        SET f.formationCode = r.formationCode, f.formationName = r.formationName,
            f.lithology = r.lithology, f.depthPoint = r.depthPoint, f.dataset = $ds
        FOREACH (_ IN CASE WHEN r.date IS NOT NULL AND r.date <> '' THEN [1] ELSE [] END |
            SET f.date = date(r.date)
        )
        MERGE (f)-[:PENETRATED_IN]->(w)
        FOREACH (_ IN CASE WHEN r.wellcode IS NOT NULL AND r.wellcode <> ''
                            AND r.date IS NOT NULL AND r.date <> '' THEN [1] ELSE [] END |
            MERGE (d:DailyReport {wellcode: r.wellcode, date: date(r.date)})
              ON CREATE SET d.dataset = $ds, d.source = 'user_submission'
            MERGE (d)-[:IN_FORMATION]->(f)
        )
    """,
}


def ingest_entity_rows(kind: str, rows: List[dict], dataset_override: str | None = None) -> int:
    """Ingest generic graph node types (mud, bits, bittypes, rigs, contractors, areas, formations)."""
    cypher = _ENTITY_CYPHER.get(kind)
    if not cypher:
        raise ValueError(f"Unsupported entity kind: {kind!r}")
    if not rows:
        return 0
    normalized_rows: List[dict] = []
    for row in rows:
        normalized = dict(row)
        if "wellcode" in normalized:
            code = normalize_wellcode(normalized.get("wellcode"))
            if not code:
                continue
            normalized["wellcode"] = code
        normalized_rows.append(normalized)
    if not normalized_rows:
        return 0
    dataset = _dataset_tag(dataset_override)
    driver = get_driver()
    setup_schema(driver)
    with driver.session() as session:
        session.run(cypher, rows=normalized_rows, ds=dataset)
    logger.info("Ingested %d %s rows (dataset=%s)", len(normalized_rows), kind, dataset)
    return len(normalized_rows)


def ingest_wells(wells: List[WellInput], dataset_override: str | None = None) -> int:
    """Upsert well metadata only (no reports). Returns number of wells written."""
    dataset = _dataset_tag(dataset_override)
    driver = get_driver()
    setup_schema(driver)
    with driver.session() as session:
        for well in wells:
            _upsert_well(session, well, dataset)
    return len(wells)


def ingest_reports(
    reports: List[DailyReportInput],
    generate_embeddings: bool = True,
    dataset_override: str | None = None,
) -> IngestResult:
    """Ingest many reports across one or more wells (auto-creates well stubs)."""
    dataset = _dataset_tag(dataset_override)
    driver = get_driver()
    setup_schema(driver)

    wellcodes = sorted({r.wellcode for r in reports})
    with driver.session() as session:
        for code in wellcodes:
            _upsert_well(session, WellInput(wellcode=code), dataset)
        for report in reports:
            _upsert_report(session, report, dataset)
        for code in wellcodes:
            _derive_well_dates(session, code)

    embeddings = 0
    if generate_embeddings:
        for report in reports:
            if embed_report(report.wellcode, report.date, report.summary):
                embeddings += 1

    return IngestResult(
        wellcode=", ".join(wellcodes),
        reports_ingested=len(reports),
        embeddings_generated=embeddings,
        dataset=dataset,
        message=f"Ingested {len(reports)} reports across {len(wellcodes)} well(s).",
    )
