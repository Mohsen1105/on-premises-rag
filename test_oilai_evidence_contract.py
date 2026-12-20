from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from neo4j import READ_ACCESS
from pydantic import ValidationError

from graph_rag import oilai_evidence_contract as contract


def request(**overrides):
    values = {
        "question": "What derived evidence is available in this window?",
        "canonical_code": "mn-291",
        "from_utc": "2003-01-04T00:00:00Z",
        "to_utc": "2003-01-05T00:00:00+00:00",
        "limit": 100,
        "read_only": True,
        "response_contract": "oilai-read-evidence/v1",
    }
    values.update(overrides)
    return contract.OILAIReadEvidenceRequest(**values)


def test_contract_returns_bounded_exact_source_key_citations(monkeypatch):
    captured = {}

    def fake_list(**kwargs):
        captured.update(kwargs)
        return [
            {
                "source_key": "OperationReport/3413333",
                "date": "2003-01-04",
                "evidence_kind": "daily_report_summary",
            }
        ]

    monkeypatch.setattr(contract, "list_oilai_daily_report_summary_evidence", fake_list)
    response = contract.query_oilai_graph_evidence(request())

    assert response.read_only is True
    assert response.response_contract == "oilai-read-evidence/v1"
    assert response.identity_quality == "derived_graph_wellcode"
    assert response.unit_quality == "not_applicable"
    assert response.citations[0].reference == (
        "GRAPH/graph-neo4j-production/DailyReport/OperationReport/3413333"
    )
    assert response.citations[0].source_key == "OperationReport/3413333"
    assert response.citations[0].source_instance == "graph-neo4j-production"
    assert captured == {
        "wellcode": "MN-291",
        "date_from": "2003-01-04",
        "date_to": "2003-01-04",
        "limit": 100,
    }


def test_contract_empty_scope_is_partial_evidence_not_synthetic(monkeypatch):
    monkeypatch.setattr(contract, "list_oilai_daily_report_summary_evidence", lambda **_: [])
    response = contract.query_oilai_graph_evidence(request())
    assert response.citations == []
    assert "Returned 0" in response.summary
    assert any("derived historical evidence" in item for item in response.limitations)
    assert any("canonical Event" in item for item in response.limitations)
    assert any("exact source_key" in item for item in response.limitations)


def test_contract_never_fabricates_a_missing_source_key(monkeypatch):
    monkeypatch.setattr(
        contract,
        "list_oilai_daily_report_summary_evidence",
        lambda **_: [{"source_key": "", "date": "2003-01-04"}],
    )
    response = contract.query_oilai_graph_evidence(request())
    assert response.citations == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"from_utc": "2003-01-04T03:30:00+03:30"},
        {"from_utc": "2003-01-04T00:00:00"},
        {"to_utc": "2003-01-04T00:00:00Z"},
        {"to_utc": "2003-02-05T00:00:01Z"},
        {"read_only": False},
        {"response_contract": "different-contract"},
        {"unexpected": "field"},
    ],
)
def test_contract_rejects_invalid_utc_window_or_noncontract_input(overrides):
    with pytest.raises(ValidationError):
        request(**overrides)


def test_contract_requires_every_field():
    values = request().model_dump()
    values.pop("limit")
    with pytest.raises(ValidationError):
        contract.OILAIReadEvidenceRequest(**values)


def test_daily_summary_query_is_read_only_and_bounded(monkeypatch):
    from graph_rag import oilai_read

    calls = []

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def run(self, cypher, **params):
            calls.append((cypher, params))
            return []

    class FakeDriver:
        def session(self, **kwargs):
            calls.append(("session", kwargs))
            return FakeSession()

    monkeypatch.setattr(oilai_read, "get_driver", lambda: FakeDriver())
    assert oilai_read.list_oilai_daily_report_summary_evidence(
        wellcode="mn-291",
        date_from="2003-01-04",
        date_to="2003-01-04",
        limit=1001,
    ) == []

    session_call, query_call = calls
    assert session_call == ("session", {"default_access_mode": READ_ACCESS})
    cypher, params = query_call
    assert "MATCH (w:Well {wellcode: $wellcode})-[:HAS_DAILY_REPORT]->(d:DailyReport)" in cypher
    assert "d.summary IS NOT NULL" in cypher
    assert "d.source_key IS NOT NULL" in cypher
    assert "LIMIT $limit" in cypher
    assert not any(token in cypher.upper() for token in ("CREATE", "MERGE", "SET ", "DELETE", "REMOVE"))
    assert params["wellcode"] == "MN-291"
    assert params["limit"] == 1000


def _request_with_client(host: str):
    from starlette.requests import Request

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oil-ai/evidence/query",
            "headers": [],
            "client": (host, 55000),
        }
    )


def test_evidence_auth_fails_closed_remotely_and_uses_bearer_token(monkeypatch):
    from graph_rag import api

    remote = _request_with_client("203.0.113.20")
    monkeypatch.delenv("OILAI_READ_TOKEN", raising=False)
    with pytest.raises(HTTPException, match="not configured") as error:
        api._verify_oilai_evidence_token(remote, None)
    assert error.value.status_code == 503

    loopback = _request_with_client("127.0.0.1")
    assert api._verify_oilai_evidence_token(loopback, None) is None

    monkeypatch.setenv("OILAI_READ_TOKEN", "typed-test-token")
    with pytest.raises(HTTPException) as error:
        api._verify_oilai_evidence_token(loopback, "Bearer wrong")
    assert error.value.status_code == 401
    assert api._verify_oilai_evidence_token(loopback, "Bearer typed-test-token") is None


def test_health_advertises_contract_and_query_route_without_token(monkeypatch):
    from graph_rag import api

    async def no_op_warmup():
        return None

    monkeypatch.delenv("OILAI_READ_TOKEN", raising=False)
    monkeypatch.setattr(api, "get_driver", lambda: object())
    monkeypatch.setattr(api, "close_driver", lambda: None)
    monkeypatch.setattr(api, "warmup_ollama", no_op_warmup)
    with TestClient(api.create_app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["oilai_evidence_contract"] == contract.CONTRACT_VERSION
    assert payload["oilai_evidence_auth"] == "loopback_only"
    assert "/oil-ai/evidence/query" in payload["routes"]
    assert "typed-test-token" not in response.text
