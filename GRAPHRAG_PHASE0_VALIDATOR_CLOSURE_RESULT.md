# Graph RAG Phase 0 Validator Closure Result

Status: closed on 2026-07-20. All validation operations in this closure were read-only against Neo4j 5.15.0 Community.

## Root cause and the slow/failing audit path

The observed failure was `neo4j.exceptions.ServiceUnavailable: Failed to read from defunct connection`, coincident with the local Docker stack restart. The prior validator held one Bolt session across every exhaustive check, had neither a transaction timeout nor an overall deadline, and emitted no per-check progress. A connection loss therefore terminated the run without telling us which query was active and discarded its in-memory completed results.

The historical 261-second run has no per-check start/end record, so it is not possible to truthfully recover the exact query active at disconnect. The exact failed operation is the defunct Bolt read; the exact high-risk slow check identified by the read-only plan review is `export_eligible_operation_blocks_have_report_and_well_links`. It expands the 4,520,413-node `OperationBlock` evidence set and its plan contains `NodeByLabelScan`, `Expand(All)`, `Expand(Into)`, `AntiSemiApply`, `SelectOrAntiSemiApply`, and a scalar `CartesianProduct`. `event_candidates_are_source_backed` has the analogous expansion/anti-join profile over 909,146 candidates. These are retained as offline evidence audits, not used as live acceptance-health checks.

The repaired validator creates and closes a fresh session for every named query. A query timeout or connection loss produces `TIMEOUT` or `ERROR`, records the exception/type/duration, closes the cached driver, preserves earlier results, and either continues or stops when `--stop-on-error` is set. The first post-change live run demonstrated that behavior: `fast_wellcode_constraint_present` returned a named Cypher `ERROR` while all seven later checks still completed; the syntax issue was then corrected.

## Query review and index decision

Every offline quality query was inspected with read-only `EXPLAIN`; every fast query was read-only `PROFILE`d (the schema check is metadata-only). The meaningful operators were:

| Offline check(s) | Plan finding | Disposition |
| --- | --- | --- |
| `no_bogus_wellcodes`, `excluded_bogus_wellcodes`, `daily_reports_have_valid_wellcode`, `daily_report_source_evidence_present`, `unresolved_daily_reports`, `daily_report_operation_backfill_complete`, `no_candidate_promoted_to_canonical_event` | `NodeByLabelScan` | Exhaustive by definition; excluded from fast mode. |
| `unique_well_wellcode` | `NodeIndexScan` | Uses existing `well_unique`. |
| `daily_report_case_mismatches`, `daily_reports_link_to_matching_well`, `daily_reports_without_matching_well` | Label/index scans plus `AntiSemiApply`; matching-Well query also uses `Expand(Into)` | Keep for offline audit; fast mode uses deterministic bounded linked paths. |
| `provenance_required_fields`, `complete_provenance_has_source_key` | Label scans, not the former all-node scan | Rewritten as label-scoped `UNION ALL` checks. Null/OR completeness predicates are not made selective by a new scalar index. |
| `operation_blocks_present_when_reports_support_them`, `event_candidates_present_when_reports_support_them` | One-row aggregate `CartesianProduct` plus label scans | Cartesian branch is scalar (one row times one row), not a data multiplication; remains offline. |
| `export_eligible_operation_blocks_have_report_and_well_links` | Label/index scans, relationship expansions, anti-joins, scalar Cartesian branch | Principal high-risk offline audit; never part of the fast gate. |
| `event_candidates_are_source_backed` | Label/index scans, relationship expansions, anti-joins, scalar Cartesian branch | Principal high-risk offline audit; fast mode probes 250 source-backed candidates. |

Fast `PROFILE` results: Well inventory uses a small `NodeByLabelScan` (6,308 nodes); duplicate Well codes use `NodeIndexScan`; the DailyReport sample uses `NodeIndexScan` plus bounded expansion; AM/AN exclusion uses `NodeIndexSeek`; provenance has five bounded label probes; and the candidate probe now uses `event_candidate_id` through `WHERE e.id IS NOT NULL` plus `ORDER BY e.id LIMIT 250` (`NodeIndexScan`).

No index migration was added and therefore no rollback exists. Existing online indexes already provide the fast-path benefit: `well_unique` (`Well.wellcode`), `daily_report_wellcode`, and `event_candidate_id`. An index on unresolved/provenance status would not make the `NULL`/`OR` completeness predicates selective, and a scalar index cannot replace the evidence-relationship completeness expansions. Adding one would change production schema without a measured benefit.

## Changes made

- `graph_rag/data_quality.py`
  - Added explicit `fast` (default) and `offline` modes.
  - Added eight bounded acceptance checks for exact Well/exclusion inventory, Well uniqueness, sampled valid DailyReport links, exact AM/AN unresolved exclusions, provenance status, source-backed candidates, and zero Event promotion.
  - Added per-check Bolt transaction timeout, overall deadline, isolated sessions, reconnect-on-failure, structured result states, timestamps, durations, samples, and Neo4j version.
  - Kept the exhaustive audit separate and rewrote its generic all-node provenance scans as label-scoped scans.
- `scripts/graph_data_quality.py`
  - Added mode, timeout/deadline, stop behavior, expectation/sample controls, live START/END output, and complete text/JSON reports.
- `test_graph_data_quality_validator.py`
  - Added seven tests for named timeout/close, overall deadline, defunct Bolt loss with partial-result preservation and continuation, explicit stop behavior, fast-mode pass behavior/invariant coverage, JSON output fields, and nonzero CLI failure exit.
- `docs/phase0/graph-rag-hardening/IMPLEMENTATION_NOTE.md`
  - Documented fast/offline usage, resource expectations, operational limits, and no-index-migration decision.

## Runtime evidence

The legacy run did not timestamp individual queries; its only usable timing evidence is a previously successful exhaustive run of about 205 seconds and the 261-second run that ended during the Docker restart. Consequently, a pre-change per-check comparison is unavailable by design - the missing observability was part of the defect.

| Fast check | First repaired run (ms) | Final warm live run (ms) |
| --- | ---: | ---: |
| `fast_well_inventory` | 441 | 288 |
| `fast_wellcode_constraint_present` | 115 | 6 |
| `fast_wellcode_duplicates` | 23 | 9 |
| `fast_daily_report_link_sample` | 238 | 59 |
| `fast_unresolved_reports_excluded` | 5 | 4 |
| `fast_provenance_status_sample` | 16 | 8 |
| `fast_source_backed_candidate_sample` | 2,904 | 6 |
| `fast_no_candidate_promoted_to_canonical_event` | 4 | 4 |
| **Total** | **3,767** | **405** |

An earlier cold probe with the former 500-candidate sample took 13,517 ms, still below the 15-second configured check timeout. The final bounded 250-candidate indexed probe avoids that edge and retains the explicit timeout protection.

## Commands and results

```powershell
.\venv\Scripts\python.exe -m pytest test_graph_data_quality_validator.py -q
# 7 passed in 1.75s

.\venv\Scripts\python.exe -m pytest test_oilai_hardening.py test_object_csv.py test_object_crud.py -q
# 30 passed in 15.59s

.\venv\Scripts\python.exe scripts\graph_data_quality.py --mode fast --fail-on-errors --check-timeout-seconds 15 --deadline-seconds 90
# exit 0; all 8 checks PASS; total 405 ms

.\venv\Scripts\python.exe scripts\graph_data_quality.py --mode fast --json --fail-on-errors --check-timeout-seconds 15 --deadline-seconds 90
# exit 0; all 8 checks PASS; total 562 ms; JSON contains mode, version,
# deadline/timeout, per-check durations/states/counts/samples/errors
```

The exhaustive command was intentionally not run:

```powershell
.\venv\Scripts\python.exe scripts\graph_data_quality.py --mode offline --fail-on-errors --check-timeout-seconds 120 --deadline-seconds 1800
```

Resource review found a healthy container but a recent restart incident, a 16 GiB container limit (4 GiB page cache, 4-8 GiB heap, 8 GiB transaction maximum), and an offline audit that must walk millions of evidence nodes and relationships. Running it immediately after the incident would not be a safe acceptance action. It remains documented for an explicit quiet maintenance window.

## Post-run health and invariants

- Docker: `ai-neo4j` was `Up 2 hours (healthy)`.
- Neo4j: 5.15.0 Community; fast validator server identity was healthy.
- Well nodes: 6,308 total; **6,306 valid/exportable**; **2 excluded console-noise**; zero unexcluded bogus Well codes; zero duplicate Well codes.
- Unresolved DailyReports: **85** excluded from crosswalk: AM-001EXP 51 and AN-001EXP 34.
- Evidence boundary: 4,520,413 `OperationBlock`; 909,146 `EventCandidate`; **0 `Event`** nodes.
- Bounded evidence checks: 4,307 matching linked DailyReports, 250 provenance rows per target label with zero violations, and 250 source-backed candidates with zero violations.

## Production-data and boundary confirmation

No graph write query, index/constraint migration, canonical `Event` creation, OIL AI central table, or candidate promotion was executed. Test fixtures are in-memory fakes only. The changed files are validation/query code, tests, and documentation; the post-run counts match the verified Phase 0 baseline and preserve the unresolved-report, `OperationBlock`, `EventCandidate`, and canonical-boundary contracts.
