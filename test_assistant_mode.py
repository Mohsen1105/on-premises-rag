"""Assistant mode: summary questions get the fixed-rule report, other questions search the well; never the LLM."""

from __future__ import annotations

import asyncio

import pytest
from neo4j import READ_ACCESS

from graph_rag import assistant_mode, cypher_guard, llm, query_service
from graph_rag.drilling_report import is_report_request
from graph_rag.query_service import QueryRequest


@pytest.mark.parametrize(
    "question",
    [
        "Summarize the drilling operations",
        "Give me a brief overview of CK-033",
        "Show the drilling report for this well",
        "detailed report on the well",
        "خلاصه عملیات حفاری را بده",
        "گزارش مهندسی چاه را بده",
        "گزارش‌ کامل",
        "خلاصه‌ای از وضعیت چاه",
    ],
)
def test_summary_and_report_requests_go_to_the_fixed_rule_report(question):
    assert is_report_request(question)


@pytest.mark.parametrize(
    "question",
    [
        "When did we have mud losses?",
        "Was there any stuck pipe?",
        "What was the cement return on the liner?",
        "وزن گل در عمق ۲۰۰۰ متر چقدر بود؟",
        "Which days reported a kick?",
    ],
)
def test_other_questions_go_to_search(question):
    assert not is_report_request(question)


@pytest.fixture
def no_llm(monkeypatch):
    async def refuse(*args, **kwargs):
        raise AssertionError("assistant mode called the LLM")

    for name in ("generate_cypher_query", "generate_answer_ollama"):
        monkeypatch.setattr(llm, name, refuse)
        monkeypatch.setattr(query_service, name, refuse)


@pytest.fixture
def routes(monkeypatch, no_llm):
    calls = []
    monkeypatch.setattr(assistant_mode, "effective_wellcode", lambda question, well: (well or "").upper() or None)
    monkeypatch.setattr(
        assistant_mode, "build_report",
        lambda *args: calls.append(("report", args)) or {
            "answer": "report", "sources": [], "context_count": 0, "status": "success",
            "answer_mode_used": "drilling_engineer", "language": "en"},
    )
    monkeypatch.setattr(
        assistant_mode, "search_well_reports",
        lambda *args: calls.append(("search", args)) or {
            "answer": "search", "sources": [], "context_count": 0, "status": "success",
            "answer_mode_used": "assistant_search", "language": "en"},
    )
    return calls


def _ask(question, wellcode="ck-033"):
    request = QueryRequest(question=question, wellcode=wellcode, date_from="2026-11-01", date_to="2026-11-30",
                           limit=5, answer_mode="assistant")
    return asyncio.run(query_service.process_query(request))


def test_process_query_routes_a_summary_to_the_report(routes):
    response = _ask("Summarize the drilling operations")
    assert routes == [("report", ("Summarize the drilling operations", "CK-033", "2026-11-01", "2026-11-30", 5))]
    assert response.answer_mode_used == "drilling_engineer"


def test_process_query_routes_other_questions_to_the_well_search(routes):
    response = _ask("When did we have mud losses?")
    assert routes == [("search", ("When did we have mud losses?", "CK-033", "2026-11-01", "2026-11-30", 5))]
    assert response.answer_mode_used == "assistant_search"


def test_assistant_mode_needs_a_well(routes):
    response = _ask("Summarize the drilling operations", wellcode=None)
    assert routes == []
    assert response.status == "selection_required"

    persian = _ask("خلاصه عملیات حفاری را بده", wellcode="")
    assert persian.language == "fa"
    assert persian.status == "selection_required"


def test_assistant_errors_do_not_show_internal_detail(monkeypatch, no_llm):
    monkeypatch.setattr(assistant_mode, "effective_wellcode", lambda question, well: "CK-033")

    def broken(*args):
        raise RuntimeError("bolt://secret-host:7687 refused")

    monkeypatch.setattr(assistant_mode, "search_well_reports", broken)
    response = _ask("When did we have mud losses?")
    assert response.status == "error"
    assert "secret-host" not in response.answer


def test_rank_reports_prefers_meaning_then_matching_words():
    rows = [
        {"date": "2026-11-01", "summary": "Drilled ahead 12 1/4 in hole.", "embedding": [1.0, 0.0]},
        {"date": "2026-11-02", "summary": "Partial mud losses while drilling, pumped LCM.", "embedding": [0.0, 1.0]},
        {"date": "2026-11-03", "summary": "Mud losses stopped after LCM pill.", "embedding": [0.1, 0.9]},
        {"date": "2026-11-04", "summary": "", "embedding": [0.0, 1.0]},
        {"date": "2026-11-05", "summary": "Rig move, no losses noted.", "embedding": None},
    ]
    ranked = assistant_mode.rank_reports(rows, [0.0, 1.0], ["mud", "losses"], limit=3)
    assert [row["date"] for row in ranked] == ["2026-11-02", "2026-11-03", "2026-11-05"]
    assert all("score" in row for row in ranked)


def test_question_terms_keep_english_and_persian_words():
    assert assistant_mode.question_terms("When did we have mud losses in CK-033?") == ["mud", "losses", "ck-033"]
    assert "تلفات" in assistant_mode.question_terms("تلفات گل کی بود؟")


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def data(self):
        return self.rows


class _Session:
    def __init__(self, rows, seen):
        self.rows, self.seen = rows, seen

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, cypher, **params):
        self.seen.append((cypher, params))
        return _Result(self.rows)


class _Driver:
    def __init__(self, rows):
        self.rows, self.seen, self.modes = rows, [], []

    def session(self, **kwargs):
        self.modes.append(kwargs)
        return _Session(self.rows, self.seen)


class _Model:
    def encode(self, text):
        class _Vector(list):
            def tolist(self):
                return list(self)

        return _Vector([0.0, 1.0])


def test_search_reads_only_the_selected_well_in_a_read_session(monkeypatch, no_llm):
    driver = _Driver([
        {"wellcode": "CK-033", "date": "2026-11-02", "summary": "Mud losses 20 bbl/h, pumped LCM.",
         "embedding": [0.0, 1.0], "rig": "R-1", "depth": 2100.0},
        {"wellcode": "CK-033", "date": "2026-11-01", "summary": "Drilled ahead.", "embedding": [1.0, 0.0],
         "rig": "R-1", "depth": 2000.0},
    ])
    monkeypatch.setattr(cypher_guard, "get_driver", lambda: driver)
    monkeypatch.setattr(assistant_mode, "get_embedding_model", lambda: _Model())

    result = assistant_mode.search_well_reports("When did we have mud losses?", "CK-033", "2026-11-01", None, 5)

    assert driver.modes == [{"default_access_mode": READ_ACCESS}]
    cypher, params = driver.seen[0]
    assert "(w:Well {wellcode: $code})-[:HAS_DAILY_REPORT]->(d:DailyReport)" in cypher
    assert params["code"] == "CK-033" and params["start"] == "2026-11-01" and params["end"] is None
    assert result["status"] == "success"
    assert result["answer_mode_used"] == "assistant_search"
    assert result["sources"][0]["date"] == "2026-11-02"
    assert result["sources"][0]["display_date"] == "1405/08/11"
    assert "2026-11-02 (1405/08/11)" in result["answer"]


def test_search_answers_in_persian_for_a_persian_question(monkeypatch, no_llm):
    driver = _Driver([{"wellcode": "CK-033", "date": "2026-11-02", "summary": "Mud losses.", "embedding": [0.0, 1.0]}])
    monkeypatch.setattr(cypher_guard, "get_driver", lambda: driver)
    monkeypatch.setattr(assistant_mode, "get_embedding_model", lambda: _Model())

    result = assistant_mode.search_well_reports("تلفات گل کی بود؟", "CK-033", None, None, 5)

    assert result["language"] == "fa"
    assert "**1405/08/11**" in result["answer"]


def test_search_without_reports_says_so(monkeypatch, no_llm):
    monkeypatch.setattr(cypher_guard, "get_driver", lambda: _Driver([]))
    result = assistant_mode.search_well_reports("When did we have mud losses?", "CK-033", None, None, 5)
    assert result["status"] == "no_results"
    assert "CK-033" in result["answer"]


def test_search_rejects_non_gregorian_dates(no_llm):
    result = assistant_mode.search_well_reports("losses?", "CK-033", "1405/08/11", None, 5)
    assert result["status"] == "error"
