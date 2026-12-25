import asyncio
from datetime import datetime, time, timezone

import jdatetime
import pytest

from graph_rag import drilling3_schedule
from graph_rag.config import Settings, _sync_time
from graph_rag.drilling3_schedule import Drilling3Sync, due_slot
from pipeline import import_drilling3
from pipeline import sync_drilling3
from pipeline.import_drilling3 import report_date


def test_daily_slot_uses_7am_tehran(monkeypatch):
    monkeypatch.setattr(drilling3_schedule, "get_settings", Settings)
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


def test_daily_time_is_a_setting(monkeypatch):
    monkeypatch.setattr(drilling3_schedule, "get_settings", lambda: Settings(drilling3_sync_time=time(3)))
    assert due_slot(datetime(2026, 12, 19, 23, 29, tzinfo=timezone.utc)) is None
    assert due_slot(datetime(2026, 12, 19, 23, 30, tzinfo=timezone.utc)) == "2026-12-20"
    assert _sync_time("") == time(7)
    assert _sync_time(" 03:15 ") == time(3, 15)
    with pytest.raises(ValueError, match="DRILLING3_SYNC_TIME"):
        _sync_time("3 am")


def test_failed_refresh_waits_before_reading_the_live_database_again(monkeypatch):
    attempts, checks = [], []

    def failing(trigger, slot):
        attempts.append(slot)
        raise RuntimeError("SQL Server is busy")

    async def no_wait(seconds):
        checks.append(seconds)
        if len(checks) == 5:
            raise asyncio.CancelledError
        if sync.job:
            await sync.job

    monkeypatch.setattr(drilling3_schedule, "get_settings", lambda: Settings(drilling3_sync_time=time(0)))
    monkeypatch.setattr(drilling3_schedule, "persisted_status", lambda: {"last_scheduled_slot": None})
    monkeypatch.setattr(drilling3_schedule, "sync_drilling3", failing)
    monkeypatch.setattr(drilling3_schedule.asyncio, "sleep", no_wait)
    sync = Drilling3Sync()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sync.schedule())
    assert len(checks) == 5
    assert len(attempts) == 1
    assert sync.error


@pytest.mark.parametrize("state, level", [(1, "SNAPSHOT"), (0, "READ COMMITTED")])
def test_live_database_is_read_without_blocking_saves(monkeypatch, state, level):
    class Source:
        def __init__(self):
            self.statements = []

        def cursor(self):
            return self

        def execute(self, statement):
            self.statements.append((statement, self.autocommit))
            return self

        def fetchval(self):
            return state

        def close(self):
            pass

    source = Source()

    def connect(connection_string, timeout, autocommit):
        source.autocommit = autocommit
        return source

    monkeypatch.setattr(import_drilling3.pyodbc, "connect", connect)
    assert import_drilling3.open_source() is source
    statements = [statement for statement, _ in source.statements]
    assert statements[-1] == f"SET TRANSACTION ISOLATION LEVEL {level}"
    assert "SET DEADLOCK_PRIORITY LOW" in statements
    assert "SET LOCK_TIMEOUT 10000" in statements
    # SNAPSHOT cannot be chosen inside an open transaction.
    assert all(autocommit for _, autocommit in source.statements)
    assert source.autocommit is False
    assert import_drilling3.pyodbc.pooling is False


@pytest.mark.parametrize("stored, jalali", [
    (datetime(1405, 4, 30), (1405, 4, 30)), (datetime(1405, 4, 30, 0, 0, 1), (1405, 4, 31)),
    (datetime(1405, 2, 28, 0, 0, 3), (1405, 2, 31)), (datetime(1405, 6, 30, 0, 0, 1), (1405, 6, 31)),
    (datetime(1405, 4, 12, 0, 0, 1), (1405, 4, 12))])
def test_days_that_a_gregorian_month_lacks_keep_their_own_report(stored, jalali):
    assert report_date(stored) == (jdatetime.date(*jalali).togregorian(), "PERSIAN", "converted_valid")
