"""Access rules for the private graph: query token, persistent ingest and object editing."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from graph_rag import api
from graph_rag.config import get_settings
from graph_rag.query_service import QueryResponse


def _request(host: str) -> Request:
    return Request({"type": "http", "method": "POST", "path": "/query", "headers": [], "client": (host, 55000)})


REMOTE = "203.0.113.20"
LOCAL = "127.0.0.1"


@pytest.fixture
def settings(monkeypatch):
    """Patch the cached settings; each test states the deployment it needs."""
    current = {"value": replace(get_settings(), graph_dataset="", ingest_api_key="", admin_api_key="")}
    monkeypatch.setattr(api, "get_settings", lambda: current["value"])

    def set_values(**values):
        current["value"] = replace(current["value"], **values)

    return set_values


def test_private_graph_query_without_token_is_local_only(monkeypatch, settings):
    monkeypatch.delenv("QUERY_API_TOKEN", raising=False)
    assert api._verify_query_token(_request(LOCAL), None) is None
    with pytest.raises(HTTPException, match="not configured") as error:
        api._verify_query_token(_request(REMOTE), None)
    assert error.value.status_code == 503


def test_private_graph_query_with_token_needs_it_from_everyone(monkeypatch, settings):
    monkeypatch.setenv("QUERY_API_TOKEN", "query-test-token")
    for host in (LOCAL, REMOTE):
        for header in (None, "Bearer wrong", "query-test-token", "Basic query-test-token"):
            with pytest.raises(HTTPException) as error:
                api._verify_query_token(_request(host), header)
            assert error.value.status_code == 401
        assert api._verify_query_token(_request(host), "Bearer query-test-token") is None


def test_public_dataset_keeps_open_demo_queries(monkeypatch, settings):
    settings(graph_dataset="public")
    monkeypatch.delenv("QUERY_API_TOKEN", raising=False)
    assert api._verify_query_token(_request(REMOTE), None) is None
    assert api._query_auth_mode() == "open_public_dataset"


def test_persistent_ingest_without_key_is_local_only_on_private_graph(settings):
    assert api._verify_persistent_ingest(_request(LOCAL), None) is None
    with pytest.raises(HTTPException, match="INGEST_API_KEY") as error:
        api._verify_persistent_ingest(_request(REMOTE), None)
    assert error.value.status_code == 503

    settings(graph_dataset="public")
    assert api._verify_persistent_ingest(_request(REMOTE), None) is None


def test_persistent_ingest_with_key_checks_it(settings):
    settings(ingest_api_key="ingest-test-key")
    with pytest.raises(HTTPException) as error:
        api._verify_persistent_ingest(_request(LOCAL), "wrong")
    assert error.value.status_code == 401
    assert api._verify_persistent_ingest(_request(REMOTE), "ingest-test-key") is None


def test_object_editing_without_admin_key_is_local_only(settings):
    assert api._verify_admin_key(_request(LOCAL), None) == "admin"
    with pytest.raises(HTTPException, match="ADMIN_API_KEY") as error:
        api._verify_admin_key(_request(REMOTE), None)
    assert error.value.status_code == 503

    settings(admin_api_key="admin-test-key")
    with pytest.raises(HTTPException) as error:
        api._verify_admin_key(_request(LOCAL), "wrong")
    assert error.value.status_code == 401
    assert api._verify_admin_key(_request(REMOTE), "admin-test-key") == "admin"


@pytest.fixture
def client(monkeypatch, settings):
    async def no_op_warmup():
        return None

    async def fake_process_query(request):
        return QueryResponse(answer="ok", sources=[], context_count=0, answer_mode_used=request.answer_mode)

    monkeypatch.setattr(api, "get_driver", lambda: object())
    monkeypatch.setattr(api, "close_driver", lambda: None)
    monkeypatch.setattr(api, "warmup_ollama", no_op_warmup)
    monkeypatch.setattr(api, "process_query", fake_process_query)
    with TestClient(api.create_app()) as test_client:
        yield test_client


def test_query_route_uses_the_token(monkeypatch, client):
    monkeypatch.setenv("QUERY_API_TOKEN", "query-test-token")
    body = {"question": "Summarize the drilling operations", "wellcode": "CK-033", "answer_mode": "assistant"}

    assert client.post("/query", json=body).status_code == 401
    assert client.post("/query-cypher", json=body).status_code == 401
    response = client.post("/query", json=body, headers={"Authorization": "Bearer query-test-token"})
    assert response.status_code == 200
    assert response.json()["answer_mode_used"] == "assistant"

    health = client.get("/health")
    assert health.json()["query_auth"] == "bearer"
    assert "query-test-token" not in health.text
