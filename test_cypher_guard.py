"""LLM-written Cypher may only read the graph."""

from __future__ import annotations

import asyncio
import re

import pytest
from neo4j import READ_ACCESS

from graph_rag import cypher_guard, prompts, query_service
from graph_rag.cypher_guard import UnsafeCypherError, ensure_read_only_cypher
from graph_rag.query_service import QueryRequest, QueryResponse


def _prompt_examples() -> list[str]:
    examples = re.findall(r"^Cypher: (.+)$", prompts.CYPHER_GENERATION_TEMPLATE, re.MULTILINE)
    return [example.replace("{{", "{").replace("}}", "}") for example in examples]


def test_every_prompt_example_passes():
    examples = _prompt_examples()
    assert len(examples) >= 7
    for example in examples:
        assert ensure_read_only_cypher(example) == example


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (dr:DailyReport) WHERE toLower(dr.summary) CONTAINS 'set casing and remove bit' RETURN dr.wellcode",
        'MATCH (dr:DailyReport) WHERE dr.summary CONTAINS "CREATE; DELETE" RETURN dr.wellcode;',
        "MATCH (w:Well) // drop nothing here\nRETURN w.wellcode, w.startDate",
        "MATCH (o:OperationBlock) RETURN o.start_time, o.wellcode",
        "MATCH (w:Well)-[:HAS_DAILY_REPORT]->(d)-[:USED_MUD]->(m) RETURN w.wellcode, m.mudTypeName",
    ],
)
def test_reads_with_keywords_in_text_or_names_pass(cypher):
    assert ensure_read_only_cypher(cypher) == cypher


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (n) DETACH DELETE n",
        "MATCH (w:Well) SET w.rig = 'x' RETURN w",
        "MATCH (w:Well) REMOVE w:Well RETURN w",
        "CREATE (w:Well {wellcode: 'X'}) RETURN w",
        "MERGE (w:Well {wellcode: 'X'}) RETURN w",
        "MATCH (w:Well) FOREACH (x IN [1] | SET w.a = x) RETURN w",
        "LOAD CSV FROM 'file:///x.csv' AS row RETURN row",
        "CALL db.labels() YIELD label RETURN label",
        "CALL apoc.periodic.iterate('MATCH (n) RETURN n', 'DELETE n', {}) YIELD batches RETURN batches",
        "MATCH (w:Well) RETURN apoc.cypher.runFirstColumnSingle('MATCH (n) DETACH DELETE n', {})",
        "MATCH (w:Well) CALL { WITH w DELETE w } IN TRANSACTIONS RETURN 1",
        "MATCH (w:Well) RETURN w; MATCH (n) DETACH DELETE n",
        "DROP INDEX dailyReportEmbeddings",
        "USE system SHOW USERS",
        "MATCH (w:Well)",
        "",
    ],
)
def test_writes_calls_files_and_extra_statements_are_refused(cypher):
    with pytest.raises(UnsafeCypherError):
        ensure_read_only_cypher(cypher)


class _FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeDriver:
    def __init__(self):
        self.calls: list[dict] = []

    def session(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeSession()


def _run(coro):
    return asyncio.run(coro)


def test_llm_mode_runs_generated_cypher_in_a_read_session(monkeypatch):
    driver = _FakeDriver()
    monkeypatch.setattr(cypher_guard, "get_driver", lambda: driver)

    async def fake_generate(question):
        return "MATCH (w:Well {wellcode: 'CK-033'}) RETURN w.wellcode AS wellcode, w.rig AS rig"

    monkeypatch.setattr(query_service, "generate_cypher_query", fake_generate)
    monkeypatch.setattr(
        query_service,
        "_execute_cypher_with_limit",
        lambda session, cypher, limit: ([{"wellcode": "CK-033", "rig": "R1"}], 1, cypher),
    )

    response = _run(query_service.run_llm_cypher_query(QueryRequest(question="Which rig drilled CK-033?", answer_mode="llm")))

    assert driver.calls == [{"default_access_mode": READ_ACCESS}]
    assert response.status == "success"


def test_llm_mode_never_runs_a_write_and_falls_back(monkeypatch):
    driver = _FakeDriver()
    monkeypatch.setattr(cypher_guard, "get_driver", lambda: driver)

    async def fake_generate(question):
        return "MATCH (n) DETACH DELETE n"

    async def fake_vector(request):
        return QueryResponse(answer="vector answer", sources=[], context_count=0, answer_mode_used="global_vector")

    def must_not_run(*args, **kwargs):
        raise AssertionError("generated write was executed")

    monkeypatch.setattr(query_service, "generate_cypher_query", fake_generate)
    monkeypatch.setattr(query_service, "run_vector_query", fake_vector)
    monkeypatch.setattr(query_service, "_execute_cypher_with_limit", must_not_run)

    response = _run(query_service.run_llm_cypher_query(QueryRequest(question="delete everything", answer_mode="llm")))

    assert driver.calls == []
    assert response.answer_mode_used == "llm_fallback_vector"
    assert "not allowed" in response.answer
