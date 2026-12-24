import logging
import math
import re
import traceback
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from graph_rag.answers import format_cypher_records_as_answer, format_mud_phrase_answer, generate_simple_answer
from graph_rag.bit_types import BIT_TYPE_DISPLAY, BIT_TYPE_OPTIONAL_MATCH, bit_type_from_row
from graph_rag.config import get_settings
from graph_rag.cypher_guard import ensure_read_only_cypher, read_session
from graph_rag.cypher_utils import apply_limit, count_subquery, strip_cypher
from graph_rag.dataset_filter import active_dataset, report_dataset_filter
from graph_rag.drilling_report import ReportLanguage, build_report, report_language
from graph_rag.embeddings import get_embedding_model
from graph_rag.llm import generate_answer_ollama, generate_cypher_query
from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import normalize_wellcode
from graph_rag.wells import effective_wellcode

logger = logging.getLogger(__name__)

_SEARCH_STOPWORDS = frozenset({
    "what", "which", "where", "when", "who", "how", "why", "well", "wells", "the", "a", "an",
    "was", "were", "is", "are", "in", "on", "at", "to", "for", "and", "or", "that", "this",
    "with", "from", "about", "used", "use", "get", "show", "list", "find", "any", "all",
    "suffering", "have", "has", "had", "did", "do", "does", "their", "there", "these", "those",
    "mud", "type", "types", "report", "reports", "daily", "drilling",
})

_DRILLING_PHRASES = (
    "kicked off", "stuck pipe", "gas show", "gas shows", "lost circulation",
    "minor losses", "pressure control", "npt", "tool failure", "bit trip",
)


def _drilling_phrase_terms(question: str) -> List[str]:
    """Extract drilling event phrases, including quoted terms like \"kicked off\"."""
    raw = question or ""
    text = re.sub(r'["\']', " ", raw.lower())
    terms: List[str] = []
    for quoted in re.findall(r'["\']([^"\']+)["\']', raw.lower()):
        phrase = quoted.strip()
        if phrase and phrase not in terms:
            terms.append(phrase)
    for phrase in _DRILLING_PHRASES:
        if phrase in text and phrase not in terms:
            terms.append(phrase)
    return terms


def _extract_summary_search_terms(question: str) -> List[str]:
    """Pull meaningful phrases/words from a natural-language question."""
    text = re.sub(r'["\']', " ", (question or "").lower())
    terms = list(_drilling_phrase_terms(question))
    for word in re.findall(r"[a-z0-9][a-z0-9'-]{2,}", text):
        if word not in _SEARCH_STOPWORDS and word not in terms:
            terms.append(word)
    return terms[:6]


def _records_to_sources(records: List[Dict], limit: int) -> List[Dict]:
    sources = []
    for row in records[:limit]:
        sources.append({
            "wellcode": row.get("wellcode", "Unknown"),
            "date": str(row.get("date", "Unknown")),
            "score": float(row.get("score", 1.0)),
            "summary": row.get("summary", "No summary available"),
            "depth": row.get("depth"),
            "fromPoint": row.get("fromPoint"),
            "toPoint": row.get("toPoint"),
            "rig": row.get("rig"),
            "contractor": row.get("contractor"),
            "mudType": row.get("mudType") or row.get("mudTypeName"),
            "bitType": row.get("bitType"),
        })
    return sources


def _is_mud_question(question: str) -> bool:
    text = (question or "").lower()
    return any(token in text for token in ("mud", "mud type", "mud weight", "mudweight"))


def _enrich_report_rows(session, rows: List[Dict]) -> List[Dict]:
    """Attach mud/bit context to DailyReport rows for the UI."""
    enriched: List[Dict] = []
    for row in rows:
        wellcode = row.get("wellcode")
        date = row.get("date")
        if not wellcode or not date:
            enriched.append(row)
            continue
        extra = session.run(
            f"""
            MATCH (d:DailyReport {{wellcode: $wellcode, date: date($date)}})
            OPTIONAL MATCH (d)<-[:HAS_DAILY_REPORT]-(w:Well)
            OPTIONAL MATCH (d)-[:USED_MUD]->(m:MudProperties)
            OPTIONAL MATCH (d)-[:USED_BIT]->(b:BitRecord)
            {BIT_TYPE_OPTIONAL_MATCH}
            RETURN w.rig AS rig, w.contractor AS contractor,
                   m.mudTypeName AS mudType, m.minWeight AS mudMinWeight, m.maxWeight AS mudMaxWeight,
                   {BIT_TYPE_DISPLAY} AS bitType, b.BitNo AS bitNumber
            """,
            wellcode=wellcode,
            date=str(date)[:10],
        ).single()
        if extra:
            row = {**row, **{k: v for k, v in dict(extra).items() if v is not None}}
        enriched.append(row)
    return enriched


class QueryRequest(BaseModel):
    question: str
    wellcode: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    limit: int = 10
    answer_mode: str = "simple"


class QueryResponse(BaseModel):
    answer: str
    sources: List[Dict]
    context_count: int
    status: str = "success"
    answer_mode_used: str = "simple"
    language: Optional[str] = None


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _summary_text_search(request: QueryRequest, terms: List[str]) -> List[Dict]:
    """Keyword search on report summaries, scoped to the active dataset."""
    if not terms:
        return []
    r_ds, r_params = report_dataset_filter("d")
    if not r_ds:
        return []

    clauses = " OR ".join(f"toLower(coalesce(d.summary, '')) CONTAINS ${f't{i}'}" for i in range(len(terms)))
    params = {f"t{i}": term for i, term in enumerate(terms)}
    params.update(r_params)

    with get_driver().session() as session:
        rows = [
            dict(rec)
            for rec in session.run(
                f"""
                MATCH (d:DailyReport)
                WHERE ({clauses}){r_ds}
                RETURN d.wellcode AS wellcode, d.date AS date, d.summary AS summary,
                       d.morningDepth AS depth, d.fromPoint AS fromPoint, d.toPoint AS toPoint,
                       1.0 AS score
                ORDER BY d.date DESC
                LIMIT $limit
                """,
                limit=request.limit,
                **params,
            )
        ]
        return _enrich_report_rows(session, rows)


def _scoped_vector_search(request: QueryRequest, query_embedding: List[float]) -> List[Dict]:
    """Semantic search limited to the active dataset (demo session / public slice).

    The global vector index returns top-K across all 600k+ reports; filtering by
    dataset afterwards misses small session uploads. Scores in-scope nodes in Python.
    """
    r_ds, r_params = report_dataset_filter("d")
    if not r_ds:
        return []

    with get_driver().session() as session:
        rows = [
            dict(rec)
            for rec in session.run(
                f"""
                MATCH (d:DailyReport)
                WHERE d.embedding IS NOT NULL{r_ds}
                RETURN d.wellcode AS wellcode, d.date AS date, d.summary AS summary,
                       d.morningDepth AS depth, d.fromPoint AS fromPoint, d.toPoint AS toPoint,
                       d.embedding AS embedding
                """,
                **r_params,
            )
        ]

    scored: List[Dict] = []
    for row in rows:
        embedding = row.pop("embedding", None)
        if not embedding:
            continue
        score = _cosine_similarity(query_embedding, list(embedding))
        if score > 0.25:
            row["score"] = score
            scored.append(row)

    scored.sort(key=lambda r: r.get("score", 0), reverse=True)
    top = scored[: request.limit]

    with get_driver().session() as session:
        return _enrich_report_rows(session, top)


def _normalize_field_name(key: str) -> str:
    """Map Cypher RETURN aliases like dr.wellcode → wellcode."""
    if "." in key:
        return key.rsplit(".", 1)[-1]
    return key


def _serialize_cypher_records(cypher_result) -> List[Dict]:
    records = []
    for record in cypher_result:
        record_dict = {}
        try:
            for key in record.keys():
                value = record[key]
                if value is None:
                    continue
                normalized_key = _normalize_field_name(key)
                if hasattr(value, "isoformat"):
                    record_dict[normalized_key] = value.isoformat()
                elif hasattr(value, "__str__"):
                    record_dict[normalized_key] = str(value)
                else:
                    record_dict[normalized_key] = value
        except Exception as exc:
            logger.error("Error processing record: %s", exc)
            continue
        if record_dict:
            records.append(record_dict)
    return records


def _cypher_sources_for_ui(records: List[Dict]) -> List[Dict]:
    """Convert graph query rows into the same shape Streamlit expects."""
    sources = []
    for row in records:
        sources.append({
            "wellcode": row.get("wellcode", "Unknown"),
            "date": str(row.get("date", "Unknown")),
            "score": 1.0,
            "summary": row.get("summary") or _format_row_as_summary(row),
            "depth": row.get("morningDepth") or row.get("depth"),
            "fromPoint": row.get("fromPoint"),
            "toPoint": row.get("toPoint"),
            "rig": row.get("rig"),
            "contractor": row.get("contractor"),
            "mudType": row.get("mudTypeName") or row.get("mudType"),
            "bitType": bit_type_from_row(row),
            "type": "cypher_result",
            "data": row,
        })
    return sources


def _format_row_as_summary(row: Dict) -> str:
    skip = {"wellcode", "date", "score", "BitTypeCode"}
    bit_label = bit_type_from_row(row)
    parts = []
    if bit_label:
        parts.append(f"bitType: {bit_label}")
    parts.extend(f"{k}: {v}" for k, v in row.items() if k not in skip and v is not None)
    return ", ".join(parts) if parts else "No summary available"


def _execute_cypher_with_limit(session, cypher: str, limit: int) -> Tuple[List[Dict], int, str]:
    """Run Cypher with a row cap and separate count for total matches."""
    limited_cypher = apply_limit(cypher, limit)
    records = _serialize_cypher_records(session.run(limited_cypher))

    total = len(records)
    try:
        count_result = session.run(count_subquery(cypher)).single()
        if count_result and count_result.get("total") is not None:
            total = int(count_result["total"])
    except Exception as exc:
        logger.warning("Count subquery failed, using fetched row count: %s", exc)

    return records, total, limited_cypher


def _bit_types_for_well(wellcode: str) -> Tuple[List[str], int]:
    with get_driver().session() as session:
        row = session.run(
            f"""
            MATCH (b:BitRecord {{wellcode: $wellcode}})
            {BIT_TYPE_OPTIONAL_MATCH}
            WITH b, {BIT_TYPE_DISPLAY} AS bitType
            RETURN collect(DISTINCT bitType) AS types, count(b) AS total
            """,
            wellcode=wellcode,
        ).single()
    if not row:
        return [], 0
    types = sorted(str(value) for value in (row.get("types") or []) if value is not None)
    return types, int(row.get("total") or 0)


def _dataset_clause(alias: str) -> str:
    """Inline ' AND <alias>.dataset = ...' scope for raw Cypher.

    Empty when no dataset is active. Keeps the public/demo session isolated
    from private production data.
    """
    dataset = active_dataset()
    if not dataset:
        return ""
    safe = dataset.replace("'", "")
    return f" AND {alias}.dataset = '{safe}'"


def _structured_graph_retry(request: QueryRequest) -> Tuple[List[Dict], int, str] | None:
    """Run known-good Cypher when the LLM query returns no rows."""
    wellcode = effective_wellcode(request.question, request.wellcode)
    if not wellcode:
        return None

    question = request.question.lower()
    if any(word in question for word in ("bit", "bits", "bit type", "bit types")):
        cypher = (
            f"MATCH (b:BitRecord {{wellcode: '{wellcode}'}}) "
            f"WHERE true{_dataset_clause('b')} "
            f"{BIT_TYPE_OPTIONAL_MATCH} "
            f"RETURN b.wellcode AS wellcode, {BIT_TYPE_DISPLAY} AS bitType, "
            "b.BitSizeCode AS BitSizeCode, b.date AS date "
            "ORDER BY date"
        )
    elif any(word in question for word in ("mud", "mud weight", "mud type")):
        cypher = (
            f"MATCH (w:Well {{wellcode: '{wellcode}'}})-[:HAS_DAILY_REPORT]->(dr:DailyReport)"
            "-[:USED_MUD]->(m:MudProperties) "
            f"WHERE true{_dataset_clause('dr')} "
            "RETURN dr.wellcode AS wellcode, m.mudTypeName AS mudTypeName, "
            "m.minWeight AS minWeight, m.maxWeight AS maxWeight, dr.date AS date "
            "ORDER BY dr.date"
        )
    else:
        return None

    with get_driver().session() as session:
        records, total, _ = _execute_cypher_with_limit(session, cypher, request.limit)
    if not records:
        return None
    logger.info("Structured retry returned %s rows for well %s", len(records), wellcode)
    return records, total, cypher


async def run_llm_cypher_query(request: QueryRequest) -> QueryResponse:
    try:
        logger.info("Deep analysis: generating Cypher for %r", request.question)
        cypher_query = strip_cypher(await generate_cypher_query(request.question))
        logger.info("Generated Cypher: %s", cypher_query)
        ensure_read_only_cypher(cypher_query)

        with read_session() as session:
            cypher_records, total_count, limited_cypher = _execute_cypher_with_limit(
                session, cypher_query, request.limit
            )
        logger.info("Cypher returned %s rows (total matches: %s)", len(cypher_records), total_count)

        if not cypher_records:
            retry = _structured_graph_retry(request)
            if retry:
                cypher_records, total_count, cypher_query = retry
                logger.info(
                    "Structured retry returned %s rows (total matches: %s)",
                    len(cypher_records),
                    total_count,
                )

        if not cypher_records:
            logger.warning("Cypher returned 0 rows — falling back to vector search")
            fallback_request = request.model_copy(
                update={"wellcode": effective_wellcode(request.question, request.wellcode) or request.wellcode}
            )
            fallback = await run_vector_query(fallback_request)
            fallback.answer = (
                "No graph query results matched your question. "
                f"Fell back to semantic search.\n\n{fallback.answer}"
            )
            fallback.answer_mode_used = "llm_fallback_vector"
            return fallback

        display_records = cypher_records[: request.limit]
        sources = _cypher_sources_for_ui(display_records)
        question_lower = request.question.lower()
        is_bit_type_query = (
            "bit" in question_lower
            and any(word in question_lower for word in ("type", "types", "used"))
            and any(bit_type_from_row(r) for r in cypher_records)
        )
        is_listing_query = any(
            word in question_lower
            for word in [
                "show", "list", "display", "give me", "get", "analyze",
                "summary", "location", "nearby", "same location", "near",
                "which", "what", "problems", "occurred",
            ]
        )

        if is_bit_type_query:
            well = display_records[0].get("wellcode", "the well")
            bit_types, bit_total = _bit_types_for_well(str(well))
            if not bit_types:
                bit_types = sorted({
                    bit_type_from_row(r) for r in cypher_records if bit_type_from_row(r)
                })
                bit_total = total_count
            answer = f"Bit types used in well {well}: {', '.join(bit_types)}"
            if bit_total > len(display_records):
                answer += (
                    f"\n\nShowing {len(display_records)} of {bit_total:,} dated bit records:"
                )
            answer += "\n\n" + format_cypher_records_as_answer(display_records)
            answer_mode_used = "llm"
        elif is_listing_query or len(cypher_records) > 5:
            answer = format_cypher_records_as_answer(display_records)
            if total_count > len(display_records):
                answer += f"\n\nShowing {len(display_records)} of {total_count:,} matching records."
            answer_mode_used = "llm"
        else:
            context_summary = f"Query Results ({len(cypher_records)} records):\n"
            for i, r in enumerate(cypher_records[:10], 1):
                context_summary += f"\n{i}. {r}\n"
            try:
                answer = await generate_answer_ollama(request.question, context_summary)
                answer_mode_used = "llm"
            except Exception as exc:
                logger.error("LLM answer generation failed: %s", exc)
                answer = format_cypher_records_as_answer(display_records)
                answer_mode_used = "llm"

        return QueryResponse(
            answer=answer,
            sources=sources,
            context_count=total_count,
            status="success",
            answer_mode_used=answer_mode_used,
        )
    except Exception as exc:
        logger.error("LLM/Cypher mode failed: %s", exc)
        logger.error(traceback.format_exc())
        try:
            fallback = await run_vector_query(request)
            fallback.answer = (
                f"Graph query mode failed ({exc}). Fell back to semantic search.\n\n{fallback.answer}"
            )
            fallback.answer_mode_used = "llm_fallback_vector"
            return fallback
        except Exception as fallback_exc:
            logger.error("Vector fallback also failed: %s", fallback_exc)
            return QueryResponse(
                answer=f"Error in LLM mode: {exc}",
                sources=[],
                context_count=0,
                status="error",
                answer_mode_used="llm",
            )


async def run_vector_query(request: QueryRequest) -> QueryResponse:
    settings = get_settings()
    model = get_embedding_model()
    query_embedding = model.encode(request.question).tolist()

    wellcode = effective_wellcode(request.question, request.wellcode)
    dataset = active_dataset()
    records: List[Dict] = []
    knowledge_sources: List[Dict] = []
    search_mode = "global_vector"

    if dataset:
        # Session/public slice: search only in-scope reports (global top-K misses small sets).
        records = _scoped_vector_search(request, query_embedding)
        search_mode = "scoped_vector"
        terms = _extract_summary_search_terms(request.question)
        phrase_terms = _drilling_phrase_terms(request.question)
        if phrase_terms:
            text_records = _summary_text_search(request, phrase_terms)
            if text_records:
                seen = {(str(r.get("wellcode")), str(r.get("date"))) for r in text_records}
                merged = list(text_records)
                for row in records:
                    key = (str(row.get("wellcode")), str(row.get("date")))
                    if key not in seen:
                        merged.append(row)
                        seen.add(key)
                records = merged[: request.limit]
                search_mode = "scoped_phrase+vector" if len(text_records) < len(records) else "scoped_phrase"
        elif not records and terms:
            records = _summary_text_search(request, terms)
            if records:
                search_mode = "scoped_text"
        with get_driver().session() as session:
            knowledge_sources = search_knowledge_nodes(session, query_embedding, request.limit)
    else:
        filters = []
        params = {"embedding": query_embedding, "limit": request.limit}
        if wellcode:
            filters.append("node.wellcode = $wellcode")
            params["wellcode"] = wellcode
        if request.date_from:
            filters.append("node.date >= date($date_from)")
            params["date_from"] = request.date_from
        if request.date_to:
            filters.append("node.date <= date($date_to)")
            params["date_to"] = request.date_to

        r_ds, r_params = report_dataset_filter("node")
        if r_ds:
            filters.append(r_ds.lstrip(" AND "))
            params.update(r_params)

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

        with get_driver().session() as session:
            indexes = session.run(
                """
                SHOW INDEXES
                YIELD name, type
                WHERE type = 'VECTOR'
                RETURN name
                """
            )
            index_names = [record["name"] for record in indexes]
            if not index_names:
                raise HTTPException(
                    status_code=500,
                    detail="No vector index found. Run pipeline/generate_embeddings.py after loading the graph.",
                )
            index_name = settings.vector_index_name if settings.vector_index_name in index_names else index_names[0]

            query = f"""
            CALL db.index.vector.queryNodes(
                '{index_name}',
                $limit,
                $embedding
            ) YIELD node, score
            {where_clause}
            WITH node, score
            OPTIONAL MATCH (node)<-[:HAS_DAILY_REPORT]-(w:Well)
            OPTIONAL MATCH (m:MudProperties {{wellcode: node.wellcode, date: node.date}})
            OPTIONAL MATCH (b:BitRecord {{wellcode: node.wellcode, date: node.date}})
            OPTIONAL MATCH (t:BitType {{code: b.BitTypeCode}})
            RETURN
                node.wellcode as wellcode,
                node.date as date,
                node.summary as summary,
                node.morningDepth as depth,
                node.fromPoint as fromPoint,
                node.toPoint as toPoint,
                w.rig as rig,
                w.contractor as contractor,
                m.mudTypeName as mudType,
                m.minWeight as mudMinWeight,
                m.maxWeight as mudMaxWeight,
                {BIT_TYPE_DISPLAY} as bitType,
                b.BitNo as bitNumber,
                score
            ORDER BY score DESC
            """
            records = [dict(r) for r in session.run(query, params)]
            knowledge_sources = search_knowledge_nodes(session, query_embedding, request.limit)

    if wellcode and records:
        normalized = normalize_wellcode(wellcode)
        records = [r for r in records if normalize_wellcode(r.get("wellcode")) == normalized]

    if not records and not knowledge_sources:
        return QueryResponse(
            answer="No relevant drilling reports found for your query.",
            sources=[],
            context_count=0,
            status="no_results",
            answer_mode_used=search_mode,
        )

    sources = _records_to_sources(records, request.limit)

    if knowledge_sources:
        sources = _merge_sources(sources, knowledge_sources, limit=request.limit)

    phrase_terms = _drilling_phrase_terms(request.question)
    answer = generate_simple_answer(request.question, records)
    if phrase_terms and _is_mud_question(request.question):
        phrase_records = _summary_text_search(request, phrase_terms) if active_dataset() else records
        phrase_answer = format_mud_phrase_answer(phrase_terms, phrase_records or records)
        if phrase_answer:
            answer = phrase_answer
            if phrase_records:
                sources = _merge_sources(
                    _records_to_sources(phrase_records, request.limit),
                    sources,
                    limit=request.limit,
                )
            search_mode = "scoped_phrase_mud" if active_dataset() else "phrase_mud"

    return QueryResponse(
        answer=answer,
        sources=sources,
        context_count=len(records) + len(knowledge_sources),
        status="success",
        answer_mode_used=search_mode,
    )


def search_knowledge_nodes(session, embedding: List[float], limit: int) -> List[Dict]:
    """Search custom knowledge object vector indexes (Lesson/Event/Document)."""
    from graph_rag.object_schema import knowledge_vector_indexes

    sources: List[Dict] = []
    try:
        existing = {
            r["name"]
            for r in session.run("SHOW INDEXES YIELD name, type WHERE type = 'VECTOR' RETURN name")
        }
    except Exception:  # noqa: BLE001
        return sources

    for index_name in knowledge_vector_indexes():
        if index_name not in existing:
            continue
        try:
            rows = session.run(
                f"""
                CALL db.index.vector.queryNodes('{index_name}', $limit, $embedding)
                YIELD node, score
                OPTIONAL MATCH (node)-[]->(w:Well)
                RETURN labels(node)[0] AS label, properties(node) AS props,
                       w.wellcode AS wellcode, score
                ORDER BY score DESC
                """,
                limit=limit,
                embedding=embedding,
            )
            for r in rows:
                props = r.get("props") or {}
                text = props.get("text") or props.get("title") or ""
                sources.append({
                    "wellcode": r.get("wellcode") or props.get("id") or r.get("label"),
                    "date": str(props.get("date") or ""),
                    "score": float(r.get("score", 0)),
                    "summary": f"[{r.get('label')}] {props.get('title') or ''}\n{text}".strip(),
                    "type": f"knowledge:{r.get('label')}",
                })
        except Exception as exc:  # noqa: BLE001
            logger.warning("Knowledge index %s search failed: %s", index_name, exc)
    return sources


def _merge_sources(*source_lists: List[Dict], limit: int) -> List[Dict]:
    merged: List[Dict] = []
    seen: set[tuple] = set()
    for sources in source_lists:
        for source in sources:
            key = (source.get("wellcode"), source.get("date"), source.get("summary", "")[:80])
            if key in seen:
                continue
            seen.add(key)
            merged.append(source)
            if len(merged) >= limit:
                return merged
    return merged


async def run_hybrid_query(request: QueryRequest) -> QueryResponse:
    """Combine semantic search with structured graph data when available.

    Structured (exact) graph data takes priority for the natural-language answer,
    because vector search runs against the global index and may miss small,
    dataset-scoped result sets.
    """
    phrase_terms = _drilling_phrase_terms(request.question)
    if phrase_terms and _is_mud_question(request.question) and active_dataset():
        phrase_records = _summary_text_search(request, phrase_terms)
        phrase_answer = format_mud_phrase_answer(phrase_terms, phrase_records)
        if phrase_answer:
            vector_result = await run_vector_query(request)
            phrase_sources = _records_to_sources(phrase_records, request.limit)
            merged_sources = _merge_sources(phrase_sources, vector_result.sources, limit=request.limit)
            return QueryResponse(
                answer=phrase_answer,
                sources=merged_sources,
                context_count=max(len(phrase_records), vector_result.context_count),
                status="success",
                answer_mode_used="hybrid_phrase_mud",
            )

    vector_result = await run_vector_query(request)
    structured = _structured_graph_retry(request)

    if not structured:
        if vector_result.status == "success" and vector_result.context_count > 0:
            phrase_answer = format_mud_phrase_answer(phrase_terms, vector_result.sources)
            if phrase_answer and _is_mud_question(request.question):
                vector_result.answer = phrase_answer
                vector_result.answer_mode_used = "hybrid_phrase_mud"
                return vector_result
            context_lines = []
            for src in vector_result.sources[:10]:
                context_lines.append(
                    f"- {src.get('wellcode')} {src.get('date')}: "
                    f"{src.get('summary', '')[:300]} "
                    f"(mud: {src.get('mudType', 'n/a')})"
                )
            context = "Matching daily reports:\n" + "\n".join(context_lines)
            try:
                vector_result.answer = await generate_answer_ollama(request.question, context)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Hybrid LLM answer (vector-only) failed: %s", exc)
        vector_result.answer_mode_used = "hybrid"
        return vector_result

    graph_records, graph_total, _ = structured
    graph_sources = _cypher_sources_for_ui(graph_records[: request.limit])
    merged_sources = _merge_sources(graph_sources, vector_result.sources, limit=request.limit)

    vector_succeeded = vector_result.status == "success" and vector_result.context_count > 0

    context_lines = [
        f"{i}. {rec}" for i, rec in enumerate(graph_records[: min(10, max(request.limit, 10))], 1)
    ]
    context = "Structured graph data:\n" + "\n".join(context_lines)
    try:
        answer = await generate_answer_ollama(request.question, context)
    except Exception as exc:  # noqa: BLE001 - fall back to a deterministic summary
        logger.warning("Hybrid LLM answer generation failed, using formatted summary: %s", exc)
        answer = format_cypher_records_as_answer(graph_records[: min(5, request.limit)])

    if graph_total > len(graph_records):
        answer += f"\n\n(Based on {len(graph_records)} of {graph_total:,} matching records.)"

    if vector_succeeded and vector_result.answer:
        answer += f"\n\n**Related report excerpts:**\n{vector_result.answer}"

    return QueryResponse(
        answer=answer,
        sources=merged_sources,
        context_count=max(vector_result.context_count, graph_total),
        status="success",
        answer_mode_used="hybrid",
    )


async def process_query(request: QueryRequest) -> QueryResponse:
    logger.info("Processing query: %s (mode=%s)", request.question, request.answer_mode)
    try:
        if request.answer_mode == "drilling_engineer":
            report = await run_in_threadpool(
                build_report, request.question, request.wellcode, request.date_from,
                request.date_to, request.limit,
            )
            return QueryResponse(**report)
        if request.answer_mode == "assistant":
            # DDR AI Assistant: fixed-rule report or a search of the well's own reports, never the LLM.
            from graph_rag.assistant_mode import run_assistant_query

            return QueryResponse(**(await run_assistant_query(request)))
        if request.answer_mode == "llm":
            return await run_llm_cypher_query(request)
        if request.answer_mode == "hybrid":
            return await run_hybrid_query(request)
        return await run_vector_query(request)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error processing query: %s", exc)
        logger.error(traceback.format_exc())
        if request.answer_mode == "drilling_engineer":
            language = ReportLanguage(report_language(request.question))
            return QueryResponse(
                answer=language.text("تهیهٔ گزارش مهندسی حفاری انجام نشد.",
                                     "The drilling engineering report could not be generated."),
                sources=[], context_count=0, status="error",
                answer_mode_used=request.answer_mode, language=language.code,
            )
        if request.answer_mode == "assistant":
            language = ReportLanguage(report_language(request.question))
            return QueryResponse(
                answer=language.text("پاسخ آماده نشد. کمی بعد دوباره بپرسید.",
                                     "The answer could not be prepared. Ask again in a moment."),
                sources=[], context_count=0, status="error",
                answer_mode_used=request.answer_mode, language=language.code,
            )
        return QueryResponse(
            answer=f"Error processing query: {exc}",
            sources=[],
            context_count=0,
            status="error",
            answer_mode_used=request.answer_mode,
        )
