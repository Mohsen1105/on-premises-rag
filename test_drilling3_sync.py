from datetime import datetime, timezone

from graph_rag.drilling3_schedule import due_slot
from pipeline import sync_drilling3


def test_daily_slot_uses_7am_tehran():
    assert due_slot(datetime(2026, 12, 20, 3, 29, 59, tzinfo=timezone.utc)) is None
    assert due_slot(datetime(2026, 12, 20, 3, 30, tzinfo=timezone.utc)) == "2026-12-20"
    assert due_slot(datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)) == "2026-12-20"
    assert due_slot(datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)) is None


def test_scheduled_refresh_does_not_read_sql_twice_for_one_slot(monkeypatch):
    class Transaction:
        def run(self, query):
            assert "SET s.sync_sequence" in query
            return self

        def single(self):
            return {"last_slot": "2026-12-20"}

    def unexpected_read():
        raise AssertionError("The scheduled slot already succeeded")

    monkeypatch.setattr(sync_drilling3, "load_source", unexpected_read)
    assert sync_drilling3.run_transaction(Transaction(), "scheduled", "2026-12-20") is None


def test_unchanged_report_keeps_its_embedding_and_nulls_ambiguous_depths(monkeypatch):
    class Transaction:
        def run(self, query):
            return [{"key": "7/2026-12-20", "summary": "Same", "ready": True}]

    def unexpected_model():
        raise AssertionError("No embedding is needed")

    monkeypatch.setattr(sync_drilling3, "get_embedding_model", unexpected_model)
    reports, embedded = sync_drilling3.embed_reports(
        Transaction(), [{"source_key": "7/2026-12-20", "summary": "Same"}]
    )
    assert embedded == 0
    assert "embedding" not in reports[0]
    assert reports[0]["fromPoint"] is None

