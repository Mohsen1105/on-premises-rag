from __future__ import annotations

from collections import deque
import json

from neo4j.exceptions import ServiceUnavailable

from graph_rag import data_quality as quality


class _FakeSession:
    def __init__(self, action):
        self.action = action
        self.closed = False

    def run(self, _query, **_params):
        if isinstance(self.action, Exception):
            raise self.action
        return _FakeResult(self.action)

    def close(self):
        self.closed = True


class _FakeResult:
    def __init__(self, row):
        self.row = row

    def single(self):
        return self.row


class _FakeDriver:
    def __init__(self, actions):
        self.actions = deque(actions)
        self.sessions = []

    def session(self):
        session = _FakeSession(self.actions.popleft())
        self.sessions.append(session)
        return session


def _zero_row(**extra):
    return {"count": 0, "samples": [], "metrics": extra}


def _patch_runtime(monkeypatch, actions):
    driver = _FakeDriver(actions)
    closed_drivers = []
    monkeypatch.setattr(quality, "get_driver", lambda: driver)
    monkeypatch.setattr(quality, "close_driver", lambda: closed_drivers.append(True))
    monkeypatch.setattr(
        quality,
        "get_neo4j_info",
        lambda _timeout: {"status": "ok", "version": "5.15.0", "edition": "community"},
    )
    return driver, closed_drivers


def test_timeout_is_named_and_failed_session_is_closed(monkeypatch):
    driver, closed_drivers = _patch_runtime(monkeypatch, [RuntimeError("Transaction timed out")])
    check = quality.QualityCheck("slow_probe", "RETURN 0 AS count, [] AS samples")

    report = quality.run_quality_validation(
        mode=quality.FAST_MODE,
        checks=(check,),
        check_timeout_seconds=1,
    )

    result = report.checks[0]
    assert result["status"] == "timeout"
    assert result["state"] == "query_failed"
    assert result["error_type"] == "RuntimeError"
    assert driver.sessions[0].closed is True
    assert closed_drivers == [True]


def test_connection_loss_preserves_completed_results_and_continues(monkeypatch):
    driver, closed_drivers = _patch_runtime(
        monkeypatch,
        [
            _zero_row(probe="first"),
            ServiceUnavailable("Failed to read from defunct connection"),
            _zero_row(probe="third"),
        ],
    )
    checks = tuple(quality.QualityCheck(name, "RETURN 0 AS count, [] AS samples") for name in ("first", "lost", "third"))

    report = quality.run_quality_validation(
        mode=quality.FAST_MODE,
        checks=checks,
        check_timeout_seconds=1,
    )

    assert [result["status"] for result in report.checks] == ["pass", "error", "pass"]
    assert [result["name"] for result in report.checks] == ["first", "lost", "third"]
    assert all(session.closed for session in driver.sessions)
    assert closed_drivers == [True]


def test_stop_on_error_stops_after_the_failed_session(monkeypatch):
    driver, closed_drivers = _patch_runtime(
        monkeypatch,
        [ServiceUnavailable("Failed to read from defunct connection"), _zero_row()],
    )
    checks = tuple(quality.QualityCheck(name, "RETURN 0 AS count, [] AS samples") for name in ("lost", "not_run"))

    report = quality.run_quality_validation(
        mode=quality.FAST_MODE,
        checks=checks,
        check_timeout_seconds=1,
        stop_on_error=True,
    )

    assert [result["name"] for result in report.checks] == ["lost"]
    assert report.checks[0]["status"] == "error"
    assert len(driver.sessions) == 1
    assert closed_drivers == [True]


def test_overall_deadline_is_a_named_timeout_result(monkeypatch):
    driver, _closed_drivers = _patch_runtime(monkeypatch, [])
    check = quality.QualityCheck("deadline_probe", "RETURN 0 AS count, [] AS samples")

    report = quality.run_quality_validation(
        mode=quality.FAST_MODE,
        checks=(check,),
        deadline_seconds=0,
    )

    result = report.checks[0]
    assert result["status"] == "timeout"
    assert result["state"] == "overall_deadline_exceeded"
    assert result["error_type"] == "OverallDeadlineExceeded"
    assert driver.sessions == []


def test_fast_mode_pass_behavior_uses_bounded_check_set(monkeypatch):
    _driver, _closed_drivers = _patch_runtime(monkeypatch, [_zero_row()])
    bounded_check = quality.QualityCheck("bounded_fast_probe", "RETURN 0 AS count, [] AS samples")
    monkeypatch.setattr(quality, "FAST_ACCEPTANCE_CHECKS", (bounded_check,))

    report = quality.run_quality_validation(mode=quality.FAST_MODE, check_timeout_seconds=1)

    assert report.mode == quality.FAST_MODE
    assert report.checks[0]["name"] == "bounded_fast_probe"
    assert report.checks[0]["status"] == "pass"


def test_fast_check_set_covers_phase_zero_acceptance_invariants():
    names = {check.name for check in quality.FAST_ACCEPTANCE_CHECKS}
    assert {
        "fast_well_inventory",
        "fast_wellcode_constraint_present",
        "fast_wellcode_duplicates",
        "fast_daily_report_link_sample",
        "fast_unresolved_reports_excluded",
        "fast_provenance_status_sample",
        "fast_source_backed_candidate_sample",
        "fast_no_candidate_promoted_to_canonical_event",
    } <= names


def test_cli_returns_nonzero_for_failed_error_check(monkeypatch, capsys):
    from scripts import graph_data_quality as cli

    report = quality.ValidationReport(
        mode=quality.FAST_MODE,
        started_at="2026-07-20T00:00:00+00:00",
        finished_at="2026-07-20T00:00:01+00:00",
        duration_ms=1,
        neo4j={"status": "ok", "version": "5.15.0"},
        check_timeout_seconds=1,
        deadline_seconds=10,
        stop_on_error=False,
        checks=[
            {
                "name": "failed_probe",
                "mode": quality.FAST_MODE,
                "severity": "error",
                "status": "fail",
                "state": "completed",
                "count": 1,
                "samples": [{"why": "fixture"}],
                "metrics": {},
                "started_at": "2026-07-20T00:00:00+00:00",
                "finished_at": "2026-07-20T00:00:01+00:00",
                "duration_ms": 1,
                "timeout_seconds": 1,
                "neo4j_version": "5.15.0",
                "error_type": None,
                "error": None,
            }
        ],
    )
    monkeypatch.setattr(cli, "run_quality_validation", lambda **_kwargs: report)

    assert cli.main(["--mode", "fast", "--fail-on-errors", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "fast"
    assert payload["neo4j"]["version"] == "5.15.0"
    assert payload["checks"][0]["duration_ms"] == 1
    assert payload["checks"][0]["timeout_seconds"] == 1
    assert payload["checks"][0]["status"] == "fail"
