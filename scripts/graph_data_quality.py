"""Run Phase 0 Graph RAG validation with bounded fast or exhaustive offline mode.

Examples:
  python scripts/graph_data_quality.py --mode fast --fail-on-errors
  python scripts/graph_data_quality.py --mode fast --json --check-timeout-seconds 15 --deadline-seconds 90
  python scripts/graph_data_quality.py --mode offline --check-timeout-seconds 120 --deadline-seconds 1800
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph_rag.data_quality import (
    FAST_DEFAULTS,
    FAST_MODE,
    OFFLINE_MODE,
    has_quality_failures,
    run_quality_validation,
)


def _progress(json_mode: bool):
    target = sys.stderr if json_mode else sys.stdout

    def emit(stage: str, event: dict) -> None:
        if stage == "start":
            print(
                "START "
                f"mode={event['mode']} check={event['name']} "
                f"timeout_seconds={event.get('timeout_seconds')} "
                f"neo4j_version={event.get('neo4j_version')}",
                file=target,
                flush=True,
            )
            return
        print(
            "END "
            f"mode={event['mode']} check={event['name']} status={event['status'].upper()} "
            f"state={event['state']} duration_ms={event['duration_ms']} "
            f"timeout_seconds={event.get('timeout_seconds')} count={event.get('count')} "
            f"error={event.get('error')!r}",
            file=target,
            flush=True,
        )

    return emit


def _text_report(report) -> None:
    print(
        "VALIDATION "
        f"mode={report.mode} neo4j_version={report.neo4j.get('version')} "
        f"neo4j_status={report.neo4j.get('status')} duration_ms={report.duration_ms} "
        f"check_timeout_seconds={report.check_timeout_seconds} "
        f"deadline_seconds={report.deadline_seconds} stop_on_error={report.stop_on_error}"
    )
    for result in report.checks:
        print(
            f"RESULT mode={result['mode']} check={result['name']} "
            f"status={result['status'].upper()} state={result['state']} "
            f"duration_ms={result['duration_ms']} timeout_seconds={result['timeout_seconds']} "
            f"neo4j_version={result['neo4j_version']} count={result['count']} "
            f"severity={result['severity']}"
        )
        if result.get("metrics"):
            print(f"  metrics: {result['metrics']}")
        for sample in result.get("samples") or []:
            print(f"  sample: {sample}")
        if result.get("error"):
            print(f"  error_type: {result.get('error_type')}")
            print(f"  error: {result['error']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the Phase 0 DDR graph evidence contract")
    parser.add_argument("--mode", choices=[FAST_MODE, OFFLINE_MODE], default=FAST_MODE)
    parser.add_argument("--sample-limit", type=int, default=20)
    parser.add_argument("--json", action="store_true", help="Emit one JSON report to stdout; progress goes to stderr")
    parser.add_argument("--fail-on-errors", action="store_true", help="Exit 1 for failed/error/timeout error checks")
    parser.add_argument("--stop-on-error", action="store_true", help="Stop after the first connection/timeout error")
    parser.add_argument("--check-timeout-seconds", type=float, default=None)
    parser.add_argument("--deadline-seconds", type=float, default=None)
    parser.add_argument("--expected-total-wells", type=int, default=FAST_DEFAULTS["expected_total_wells"])
    parser.add_argument("--expected-valid-wells", type=int, default=FAST_DEFAULTS["expected_valid_wells"])
    parser.add_argument("--expected-excluded-bogus-wells", type=int, default=FAST_DEFAULTS["expected_excluded_bogus_wells"])
    parser.add_argument("--expected-unresolved-reports", type=int, default=FAST_DEFAULTS["expected_unresolved_reports"])
    parser.add_argument("--well-sample-limit", type=int, default=FAST_DEFAULTS["well_sample_limit"])
    parser.add_argument("--daily-report-sample-limit", type=int, default=FAST_DEFAULTS["daily_report_sample_limit"])
    parser.add_argument("--provenance-sample-limit", type=int, default=FAST_DEFAULTS["provenance_sample_limit"])
    parser.add_argument("--candidate-sample-limit", type=int, default=FAST_DEFAULTS["candidate_sample_limit"])
    args = parser.parse_args(argv)

    default_timeout = 15.0 if args.mode == FAST_MODE else 120.0
    default_deadline = 90.0 if args.mode == FAST_MODE else 1800.0
    expectations = {
        "expected_total_wells": args.expected_total_wells,
        "expected_valid_wells": args.expected_valid_wells,
        "expected_excluded_bogus_wells": args.expected_excluded_bogus_wells,
        "expected_unresolved_reports": args.expected_unresolved_reports,
        "well_sample_limit": max(1, args.well_sample_limit),
        "daily_report_sample_limit": max(1, args.daily_report_sample_limit),
        "provenance_sample_limit": max(1, args.provenance_sample_limit),
        "candidate_sample_limit": max(1, args.candidate_sample_limit),
    }
    report = run_quality_validation(
        mode=args.mode,
        sample_limit=args.sample_limit,
        check_timeout_seconds=args.check_timeout_seconds or default_timeout,
        deadline_seconds=args.deadline_seconds or default_deadline,
        stop_on_error=args.stop_on_error,
        expectations=expectations,
        progress=_progress(args.json),
    )
    if args.json:
        print(json.dumps(report.__dict__, indent=2, default=str))
    else:
        _text_report(report)

    return 1 if args.fail_on_errors and has_quality_failures(report.checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
