# OIL AI Phase 0 Graph RAG Hardening Note

This work keeps Graph RAG as a read-only historical evidence producer for later OIL AI integration. It does not create a central OIL AI database and does not promote `EventCandidate` nodes to canonical `Event` nodes.

## Identity and source contract

- `Well.wellcode` is the normalized persisted DDR `WellCode`: trim, uppercase, preserve hyphens, and reject SQL-console output.
- `BaseForm.Id` is the DDR source-row key for a well. `FieldName + '-' + WellNo` composition is permitted only with the explicit reviewed-legacy override.
- Finalized imports require `ddr_export_manifest.json` with contract version `oil_ai_phase0_v1`, Drilling2 as the source, corrected read-only views, passed calendar conversion, and zero unflagged DrillDate fallbacks.
- Date-bearing rows keep `SourceDate`, `SourceCalendar`, and `GregorianDate` separately. Invalid, unresolved, or incomplete finalized date metadata is quarantined.
- Formation/lithology imports preserve source identifiers and names plus source depth value, unit, and datum. The loader performs no depth-unit or datum conversion.

See `DDR_EXPORT_CONTRACT.md` for the complete file and field contract.

## Safety and legacy migration

The cleanup scripts default to dry-run, write timestamped artifacts outside the graph transaction, and use `elementId()`:

```bash
python scripts/cleanup_bogus_wellcode.py
python scripts/cleanup_bogus_wellcode.py --execute --mode exclude
python scripts/normalize_daily_report_wellcodes.py
python scripts/normalize_daily_report_wellcodes.py --execute
python scripts/backfill_legacy_provenance.py
python scripts/backfill_legacy_provenance.py --execute --batch-id <reviewed-batch-id>
```

Bogus wells are excluded with `excluded_from_crosswalk`, `exclusion_reason`, and `excluded_at`. Destructive deletion additionally requires `--owner-approved-delete`. Case-only DailyReport changes are refused if any normalized `(wellcode, date)` collision exists. AM-001EXP and AN-001EXP remain evidence-bearing unresolved reports; the job never creates unsupported Well nodes for them.

Legacy provenance is deliberately `partial_legacy`. Missing exact DDR row keys, original source dates, calendar identities, units, or datums are left null or marked `unknown_legacy`; they are never inferred and presented as exact source facts.

## Evidence backfill

```bash
python -m pipeline.extract_operations --batch-size 1000
```

The versioned parser reads `DailyReport.dailyReport`, preserves both `DailyReport.dailyReport` and `DailyReport.summary`, writes source-backed `OperationBlock` nodes, and marks every source report with a terminal parse status. Rule matches create only `EventCandidate` nodes with candidate status, rule identity, matched terms, confidence, and an `EVIDENCED_BY` relationship. Stable derived IDs and parser status make reruns restartable and idempotent.

## Read and verification surfaces

- `GET /oil-ai/wells`
- `GET /oil-ai/daily-reports`
- `GET /oil-ai/formation-facts`
- `GET /oil-ai/operation-blocks`
- `GET /oil-ai/event-candidates`
- `GET /oil-ai/knowledge-evidence`

All six surfaces return evidence text and available provenance and require an exact valid, non-excluded Well relationship.

```bash
python scripts/graph_data_quality.py --mode fast --fail-on-errors --check-timeout-seconds 15 --deadline-seconds 90
python scripts/validate_oilai_exports.py --require-supported-nonempty --limit 1
python -m pytest test_oilai_hardening.py test_object_csv.py test_object_crud.py -q
```

## Validator operation modes

`graph_data_quality.py` defaults to the bounded `fast` acceptance mode. It opens a fresh Bolt session for each named check, prints `START` and `END` records with duration, and preserves already-completed results if a later query times out or loses its connection. The gate checks the exact Phase 0 Well inventory and exclusions, schema-enforced Well uniqueness, bounded matching Well-to-DailyReport paths, the exact AM-001EXP/AN-001EXP unresolved exclusion count, bounded provenance and source-backed candidate probes, and the zero-canonical-candidate boundary. `--json` emits the same mode, per-check duration, timeout/error state, version, counts, and samples in machine-readable form.

Use `offline` only for an explicitly scheduled maintenance window:

```bash
python scripts/graph_data_quality.py --mode offline --fail-on-errors --check-timeout-seconds 120 --deadline-seconds 1800
```

It is an exhaustive evidence audit: it scans up to 609,703 `DailyReport`, 4,520,413 `OperationBlock`, and 909,146 `EventCandidate` nodes and expands their evidence relationships. It is not an API-health probe. Reserve the configured Neo4j capacity (4 GiB page cache, 4-8 GiB heap, 8 GiB transaction memory, 16 GiB container limit), avoid concurrent bulk work, and stop/review if the host or Docker stack is unstable. The pre-hardening live audit took 205-261 seconds and one 261-second run ended with a defunct Bolt connection during a Docker restart; the explicit 30-minute offline deadline is a safety ceiling, not a runtime promise.

No validator index migration is required. Fast Well identity, unresolved-report, and candidate ordering probes use the existing `well_unique`, `daily_report_wellcode`, and `event_candidate_id` range indexes. The exhaustive provenance predicates use null/OR tests and relationship completeness checks use expansions; adding scalar indexes would not make those full-audit predicates selective. There is therefore no index rollback to perform.

The final executed counts, artifacts, checks, provenance coverage, and representative evidence are recorded in the repository-root `PHASE0_FINALIZATION_RESULT.md`.
