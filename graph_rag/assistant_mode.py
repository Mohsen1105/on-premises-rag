"""Assistant mode for the DDR AI Assistant (RigOxin-Web).

One question box, three paths, no LLM:
- mud losses, and when casing, liners and cement were done, are answered from recorded facts (well_answers);
- a summary or report of the well goes to the fixed-rule engineering report (drilling_report.build_report);
- any other question ranks the selected well's own daily reports by meaning (embeddings), with a keyword
  fallback for reports that have no embedding.

The well is required. The vector index returns the top matches across the whole graph before any filter,
so a single well often gets nothing back from it; this mode scores only that well's reports instead.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import date
from typing import Dict, List, Optional

from starlette.concurrency import run_in_threadpool

from graph_rag.cypher_guard import read_session
from graph_rag.dataset_filter import report_dataset_filter, well_dataset_filter
from graph_rag.drilling_report import ReportLanguage, build_report, is_report_request, local_date, report_language
from graph_rag.embeddings import get_embedding_model
from graph_rag.well_answers import answer_topic, question_topic
from graph_rag.wells import effective_wellcode

logger = logging.getLogger(__name__)

ASSISTANT_MODE = "assistant"
SEARCH_MODE_USED = "assistant_search"
EXCERPT_LENGTH = 180
_MIN_SCORE = 0.15

_STOPWORDS = frozenset({
    "what", "which", "where", "when", "who", "how", "why", "the", "a", "an", "was", "were", "is", "are",
    "in", "on", "at", "to", "for", "and", "or", "that", "this", "with", "from", "about", "did", "do",
    "does", "any", "all", "show", "list", "find", "well", "wells", "report", "reports", "daily", "day",
    "days", "there", "have", "has", "had", "our", "we", "it", "its", "of", "by",
})


def question_terms(question: str) -> List[str]:
    """Words worth matching in report text: English or Persian, at least three letters, no stopwords."""
    text = (question or "").casefold().replace("ي", "ی").replace("ك", "ک")
    terms: List[str] = []
    for word in re.findall(r"[a-z0-9][a-z0-9'-]{2,}|[\u0600-\u06ff]{3,}", text):
        if word not in _STOPWORDS and word not in terms:
            terms.append(word)
    return terms[:8]


def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def rank_reports(rows: List[Dict], question_embedding: Optional[List[float]], terms: List[str], limit: int) -> List[Dict]:
    """Best matches first. Meaning counts most; each matched word adds a little, so exact terms win ties."""
    ranked = []
    for row in rows:
        summary = (row.get("summary") or "").casefold()
        if not summary.strip():
            continue
        hits = sum(1 for term in terms if term in summary)
        embedding = row.get("embedding")
        meaning = _cosine(question_embedding, embedding) if question_embedding and embedding else 0.0
        score = meaning + (0.1 * hits / len(terms) if terms else 0.0)
        if meaning == 0.0 and hits == 0:
            continue
        if score < _MIN_SCORE and hits == 0:
            continue
        ranked.append((score, str(row.get("date") or ""), row))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [{**row, "score": round(score, 4)} for score, _, row in ranked[: max(1, limit)]]


def load_well_reports(code: str, start: Optional[str], end: Optional[str]) -> List[Dict]:
    """The well's active daily reports in the period, read-only. Retired reports have lost the label."""
    well_scope, well_params = well_dataset_filter("w")
    report_scope, report_params = report_dataset_filter("d")
    with read_session() as session:
        return session.run(
            f"""
            MATCH (w:Well {{wellcode: $code}})-[:HAS_DAILY_REPORT]->(d:DailyReport)
            WHERE d.wellcode = $code
              AND coalesce(w.excluded_from_crosswalk, false) = false
              AND coalesce(d.excluded_from_crosswalk, false) = false
              AND ($start IS NULL OR d.date >= date($start))
              AND ($end IS NULL OR d.date <= date($end)){well_scope}{report_scope}
            RETURN d.wellcode AS wellcode, toString(d.date) AS date, d.summary AS summary,
                   d.morningDepth AS depth, d.fromPoint AS fromPoint, d.toPoint AS toPoint,
                   w.rig AS rig, w.contractor AS contractor, d.embedding AS embedding
            ORDER BY d.date
            """,
            code=code, start=start, end=end, **(well_params | report_params),
        ).data()


def _excerpt(text: str) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= EXCERPT_LENGTH else text[: EXCERPT_LENGTH - 1].rstrip() + "…"


def _shown_date(day: str, lang: ReportLanguage) -> str:
    try:
        jalali = local_date(day)
    except ValueError:
        return day
    return jalali if lang.code == "fa" else f"{day} ({jalali})"


def search_well_reports(question: str, wellcode: str, date_from: Optional[str], date_to: Optional[str], limit: int) -> Dict:
    lang = ReportLanguage(report_language(question))
    text = lang.text

    def result(answer, *, sources=None, total=0, status="success"):
        return {"answer": answer, "sources": sources or [], "context_count": total, "status": status,
                "answer_mode_used": SEARCH_MODE_USED, "language": lang.code}

    try:
        start = date.fromisoformat(date_from).isoformat() if date_from else None
        end = date.fromisoformat(date_to).isoformat() if date_to else None
    except ValueError:
        return result(text("تاریخ آغاز و پایان را با قالب میلادی YYYY-MM-DD وارد کنید.",
                           "Enter dates in Gregorian YYYY-MM-DD format."), status="error")

    rows = load_well_reports(wellcode, start, end)
    if not rows:
        return result(text("برای چاه **{code}** در بازهٔ انتخاب‌شده گزارش روزانه‌ای پیدا نشد.",
                           "No daily reports were found for well **{code}** in the selected date range.", code=wellcode),
                      status="no_results")

    terms = question_terms(question)
    embedding = None
    if any(row.get("embedding") for row in rows):
        embedding = get_embedding_model().encode(question).tolist()
    matches = rank_reports(rows, embedding, terms, limit)
    if not matches:
        return result(text("در گزارش‌های چاه **{code}** مطلبی مرتبط با این پرسش پیدا نشد.",
                           "Nothing in the reports of well **{code}** matches this question.", code=wellcode),
                      status="no_results")

    lines = [text("{count} گزارش روزانهٔ چاه **{code}** به این پرسش نزدیک‌تر است:",
                  "The {count} daily reports of well **{code}** closest to this question:",
                  count=len(matches), code=wellcode)]
    sources = []
    for row in matches:
        day = row.get("date") or ""
        shown = _shown_date(day, lang)
        lines.append(f"- **{shown}**: {_excerpt(row.get('summary'))}")
        sources.append({
            "wellcode": row.get("wellcode") or wellcode,
            "date": day,
            "display_date": local_date(day) if day else "",
            "summary": row.get("summary") or "",
            "score": row.get("score"),
            "depth": row.get("depth"),
            "rig": row.get("rig"),
        })
    return result("\n".join(lines), sources=sources, total=len(matches))


async def run_assistant_query(request) -> Dict:
    """Route one assistant question. Returns the QueryResponse fields; never calls the LLM."""
    lang = ReportLanguage(report_language(request.question))
    code = effective_wellcode(request.question, request.wellcode) if request.wellcode else None
    if not code:
        return {"answer": lang.text("ابتدا یک چاه انتخاب کنید.", "Select a well first."), "sources": [],
                "context_count": 0, "status": "selection_required", "answer_mode_used": ASSISTANT_MODE,
                "language": lang.code}
    if topic := question_topic(request.question):
        return await run_in_threadpool(answer_topic, topic, request.question, code, request.date_from,
                                       request.date_to, request.limit)
    if is_report_request(request.question):
        return await run_in_threadpool(build_report, request.question, code, request.date_from,
                                       request.date_to, request.limit)
    return await run_in_threadpool(search_well_reports, request.question, code, request.date_from,
                                   request.date_to, request.limit)
