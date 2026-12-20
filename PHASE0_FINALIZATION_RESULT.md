# Graph RAG Phase 0 Finalization Result
## Status
PASS — all Phase 0 graph acceptance gates pass; the only incomplete lineage is explicitly classified legacy source data, and the 85 unsupported reports are safely excluded rather than linked to invented Well nodes.

## Changed Files

- `graph_rag/wellcodes.py` — shared trim/uppercase/hyphen-preserving normalizer and anchored SQL-console-noise rejection policy.
- `graph_rag/ddr_contract.py` — versioned DDR manifest and strict source/Gregorian date acceptance contract.
- `pipeline/extract_from_rdbms.py` — corrected read-only Drilling2 view exporter using persisted `WellCode` and `BaseForm.Id`.
- `pipeline/load_graph.py` — strict contract validation, quarantine output, provenance-aware loading, formation/lithology loading, and operation/candidate writes.
- `pipeline/sync_incremental.py` — contract-aware incremental staging and invalid-date quarantine.
- `pipeline/run_pipeline.py` — corrected step selection and contract/legacy flags.
- `pipeline/extract_operations.py` — restartable pending-status backfill with exact metrics.
- `graph_rag/operation_extraction.py` — `operation_blocks_v2` structured parser and `event_candidate_rules_v1` candidate rules.
- `graph_rag/schema.py` — OperationBlock/EventCandidate constraints, formation source-key constraint, and parser-status index.
- `scripts/cleanup_bogus_wellcode.py` — two-node dry run, `elementId()`, external backup, non-destructive exclusion, and owner-approved deletion guard.
- `scripts/normalize_daily_report_wellcodes.py` — collision-safe case normalization/relink and unresolved-report exclusion.
- `scripts/backfill_legacy_provenance.py` — honest, restartable `partial_legacy` provenance backfill.
- `graph_rag/oilai_read.py` — six evidence/provenance exports with exact valid-Well paths and exclusion filters.
- `graph_rag/wells.py` and `graph_rag/well_profile.py` — shared normalization/rejection in lookup and profile filters.
- `graph_rag/ingest_service.py` and `graph_rag/object_service.py` — shared normalization on generic ingest/link lookup; formation imports no longer create unsupported Well stubs.
- `graph_rag/data_quality.py` and `scripts/graph_data_quality.py` — executable Phase 0 acceptance checks.
- `scripts/validate_oilai_exports.py` — strict nonempty/export evidence and provenance validator.
- `test_oilai_hardening.py` — focused identity, noise, manifest, date, parser, candidate, and export tests.
- `docs/phase0/graph-rag-hardening/IMPLEMENTATION_NOTE.md` — final operator workflow.
- `docs/phase0/graph-rag-hardening/DDR_EXPORT_CONTRACT.md` — finalized file/field/row contract.
- `docs/phase0/graph-rag-hardening/cypher/01_data_quality_checks.cypher` — current quality spot checks.
- `docs/phase0/graph-rag-hardening/cypher/02_bogus_well_cleanup.cypher` — current two-node, non-destructive cleanup example.
- `docs/phase0/graph-rag-hardening/cypher/06_oilai_export_queries.cypher` — current six-surface export queries.
- `Graph_RAG_Schema.md` and `Readme.md` — persisted-key, provenance, date, formation, and evidence semantics.
- `PHASE0_FINALIZATION_RESULT.md` — this executed result.

## Graph Data Actions

- Live Neo4j changed: **yes**. No relational/OIL AI database was created or changed.
- Bogus-Well dry run: 2 exact nodes matched; both had 0 relationships. External execution backup: `backups/bogus_wellcode_backup_20260719T173534934196Z.json`. Execution marked both `excluded_from_crosswalk=true` with `exclusion_reason='sql_console_noise_wellcode'`; deleted: 0.
- DailyReport dry run: 114 case-only candidates, 0 normalized `(wellcode,date)` collisions, and 85 unresolved reports. External execution backup: `backups/daily_report_wellcode_backup_20260719T173538902770Z.json`. Execution changed/relinked 114, marked 85 unresolved/excluded, skipped 0, and created no Well for AM-001EXP or AN-001EXP.
- Normalization idempotency rerun: 0 case candidates, 0 conflicts, 0 unresolved updates, 85 already marked. Artifact: `backups/daily_report_wellcode_backup_20260719T182959890982Z.json`.
- Legacy provenance execution: Well 6,306; DailyReport 609,703 (609,589 plus a 114-row completion pass); Formation 529,960. Execution rollback artifacts: `backups/legacy_provenance_rollback_20260719T173547266116Z.json` and `backups/legacy_provenance_rollback_20260719T173957569258Z.json`.
- Provenance idempotency rerun: Well/DailyReport/Formation eligible updates all 0; preexisting coverage 6,306/609,703/529,960. Artifact: `backups/legacy_provenance_rollback_20260719T183028120524Z.json`.
- Evidence backfill created 4,520,413 OperationBlock and 909,146 EventCandidate nodes. Canonical Event created: 0.
- Original evidence was preserved: 609,703/609,703 DailyReport nodes retain nonempty `dailyReport`; 609,703/609,703 retain nonempty `summary`.

## Test Results

- `.\venv\Scripts\python.exe -m pytest test_oilai_hardening.py test_object_csv.py test_object_crud.py -q` — **30 passed, 0 failed** in 9.27s. This includes unit coverage and live Neo4j CRUD integration coverage.
- `.\venv\Scripts\python.exe -m compileall -q graph_rag pipeline scripts test_oilai_hardening.py` — **PASS**, exit 0.
- `.\venv\Scripts\python.exe scripts\graph_data_quality.py --fail-on-errors` — **PASS**, exit 0; all 15 error-level checks passed and both informational observations matched expectations.
- `.\venv\Scripts\python.exe scripts\validate_oilai_exports.py --require-supported-nonempty --limit 1` — **PASS**, exit 0; wells, daily reports, formation facts, operation blocks, event candidates, and knowledge evidence were all nonempty, with 0 validator errors.
- `.\venv\Scripts\python.exe -m pipeline.extract_operations --batch-size 1000 --max-batches 1` after completion — processed 0, created 0 blocks/candidates, duplicates 0, pending prepared 0; restartability confirmed.
- Neo4j emitted informational missing-property notifications for optional legacy `source_table`/`source_date` fields. The returned value is null by design under `partial_legacy`; this was not treated as exact lineage.

## Data Quality Results

- `no_bogus_wellcodes`: 0, PASS.
- `excluded_bogus_wellcodes`: 2, OBSERVED/expected.
- `unique_well_wellcode`: 0, PASS.
- `daily_reports_have_valid_wellcode`: 0, PASS.
- `daily_report_source_evidence_present`: 0, PASS.
- `daily_report_case_mismatches`: 0, PASS.
- `daily_reports_link_to_matching_well`: 0, PASS.
- `daily_reports_without_matching_well`: 0, PASS.
- `unresolved_daily_reports`: 85, OBSERVED/expected.
- `provenance_required_fields`: 0, PASS.
- `complete_provenance_has_source_key`: 0, PASS; no node claims complete/derived-complete provenance without an exact key.
- `operation_blocks_present_when_reports_support_them`: 0, PASS; sample metrics were 609,703 source reports and 4,520,413 blocks.
- `daily_report_operation_backfill_complete`: 0, PASS.
- `event_candidates_present_when_reports_support_them`: 0, PASS; sample metrics were 263,380 keyword-supporting reports and 909,146 candidates.
- `export_eligible_operation_blocks_have_report_and_well_links`: 0, PASS.
- `event_candidates_are_source_backed`: 0, PASS.
- `no_candidate_promoted_to_canonical_event`: 0, PASS; total Event nodes: 0.

Additional exact observations: 609,618 DailyReports have exact valid Well links; the other 85 are deliberately excluded unresolved evidence. Export-eligible evidence comprises 4,519,859 OperationBlocks and 909,106 EventCandidates. The remaining 554 blocks and 40 candidates derive from the 85 excluded unresolved reports and cannot enter an OIL AI export because they lack an exact valid-Well path.

## Crosswalk Evidence

- DDR verified snapshot (2026-07-14): 6,306 wells.
- Current Graph: 6,308 Well nodes total; 6,306 valid/exportable and 2 invalid/excluded.
- Exact valid DDR-to-Graph matches: 6,306/6,306 (100%).
- Graph-only valid values: 0. DDR-only values: 0.
- Graph-only invalid audit values, both excluded: `(6306 rows affected)` and `Completion time: 2025-11-07T11:37:47.8770515+03:30`.
- Case corrections: 114 reports normalized and linked; post-run case mismatches: 0.
- Unresolved: 85 reports — AM-001EXP 51 and AN-001EXP 34. No source-backed Well exists for either code, so both remain excluded.
- MN-499: exact `Well.wellcode='MN-499'`; source wellcode MN-499, rig GPTO3, contractor GPTKISH, area 6, location W086S, 137 linked reports from 2024-08-31 through 2025-01-14. Its legacy source key remains null under `partial_legacy`, rather than being fabricated.

## Provenance Coverage

| Node label | Covered scope | Provenance status | Required-field coverage | Exact source key | Exact source date |
|---|---:|---|---:|---:|---:|
| Well | 6,306 valid of 6,308 total | `partial_legacy` 6,306 | 6,306/6,306 (100%) | 0 | n/a |
| DailyReport | 609,703 | `partial_legacy` 609,703 | 609,703/609,703 (100%) | 0 | 0 |
| Formation | 529,960 | `partial_legacy` 529,960 | 529,960/529,960 (100%) | 0 | 0 |
| OperationBlock | 4,520,413 | `derived_from_partial_legacy` 4,520,413 | 4,520,413/4,520,413 (100%) | 0 | 0 |
| EventCandidate | 909,146 | `derived_from_partial_legacy` 909,146 | 909,146/909,146 (100%) | 0 | 0 |

Required-field coverage means known `source_system`, `source_table` or `source_object`, `source_wellcode`, load batch, load time, provenance status, and calendar/date-quality classification where applicable. It does not imply an exact row key/date.

- DailyReport date quality: `legacy_unverified` 609,702; `unresolved_legacy` 1.
- Formation date quality: `legacy_unverified` 529,959; `unresolved_legacy` 1.
- OperationBlock date quality: `legacy_unverified` 4,520,410; `unresolved_legacy` 3.
- EventCandidate date quality: `legacy_unverified` 909,145; `unresolved_legacy` 1.
- All 529,960 legacy Formation nodes now expose source depth value/unit/datum fields; units and datums are explicitly `unknown_legacy` for all 529,960, with no conversion.

## Evidence Backfill

- Daily reports processed: 609,703.
- Parsed: 609,702; skipped: 1; failed: 0; pending: 0; duplicate writes: 0.
- The one skip is GL-020: `Operation Details: ... # Description: ###`; its source has no description text, so `skipped_no_blocks` is correct and the original DailyReport remains unchanged.
- OperationBlock: 4,520,413 total; EventCandidate: 909,146 total; Event: 0.
- Parser: `operation_blocks_v2`; candidate rules: `event_candidate_rules_v1`.
- Batch evidence counts (OperationBlock/EventCandidate): `graph_load_20260719T174013Z` 1,024/196; `...T174148Z` 11,376/1,758; `...T174205Z` 34,180/6,206; `...T174317Z` 29,396/5,518; `...T174351Z` 4,444,437/895,468.
- Stable derived IDs, uniqueness constraints, per-report parser version/status, and pending batches provide restartability. The post-completion rerun performed zero work.
- Every candidate has `event_family_candidate`, `event_type_candidate`, confidence, matched terms/rules, exact block source text, `is_candidate=true`, `canonical_status='candidate'`, and `EVIDENCED_BY` evidence.

## Representative Queries

- Well — `list_oilai_wells(q="MN-499", limit=1)`: MN-499, GPTO3/GPTKISH, 137 reports, 2024-08-31 through 2025-01-14, DDR `partial_legacy` provenance.
- Daily report — `list_oilai_daily_reports(wellcode="AB-402WO1", limit=1)`: 2024-09-22; summary `CONTRACTOR WAITING DUE TO LACK OF AIR TONG`; original `daily_report` is `Operation Details: Waiting/Contractor Waiting/Rig Accessory/Mud System/Standpipe # Description: CONTRACTOR WAITING DUE TO LACK OF AIR TONG ###`; exact Well link true.
- Formation/lithology — `list_oilai_formation_facts(wellcode="LL-015WO1", limit=1)`: 1957-02-17, `Asmari | No Sample @ 0.0`, formation code 079, source unit/datum `unknown_legacy`, `partial_legacy` provenance.
- Operation block — `list_oilai_operation_blocks(wellcode="AB-402WO1", q="waiting", limit=1)`: `OPBLOCK|AB-402WO1|2024-09-22|000`, activity `Waiting/Contractor Waiting/Rig Accessory/Mud System/Standpipe`, confidence 0.99, source text `Operation Details: Waiting/Contractor Waiting/Rig Accessory/Mud System/Standpipe # Description: CONTRACTOR WAITING DUE TO LACK OF AIR TONG`.
- Event candidate — `list_oilai_event_candidates(wellcode="AB-402WO1", event_type="waiting", limit=1)`: `npt/waiting_or_delay`, confidence 0.72, matched term `WAITING`, rule `waiting_delay_terms_v1`, same source text, `is_candidate=true`, `canonical_status='candidate'`.
- Summary evidence — `list_oilai_knowledge_evidence(wellcode="AB-402WO1", q="waiting", limit=1)`: `daily_report_summary`, evidence `CONTRACTOR WAITING DUE TO LACK OF AIR TONG`, embedding present, length 42, `partial_legacy` provenance.

## Remaining Questions

- Do authoritative DDR source records or an approved alias table establish AM-001EXP and AN-001EXP as real wells? Until supplied, the 85 reports must remain unresolved/excluded.
- Can the corrected DDR export recover exact source row keys, original source dates/calendars, formation/lithology source IDs, and depth units/datums for the legacy graph population? A re-export would upgrade those rows from `partial_legacy`.
- Is the empty GL-020 operation description an upstream source defect to correct, or an intentional empty activity row?
- Before any later canonical-event promotion, drilling-domain owners must approve the Phase 0 candidate taxonomy, term rules, and confidence thresholds.

## Phase 0 Contract

- Well identity: normalized persisted DDR `WellCode` is the business key; DDR `BaseForm.Id` is the exact well source key. Legacy `FieldName-WellNo` composition requires explicit override. Blank and console-noise values are rejected; invalid/excluded values never enter crosswalk exports.
- Date/calendar: finalized rows carry separate `SourceDate`, `SourceCalendar`, and ISO `GregorianDate`; accepted quality is `valid`, `verified`, or `converted_valid`. Missing/invalid/unresolved finalized rows are quarantined. Explicit legacy rows remain `legacy_unverified`/`unresolved_legacy` with `unknown_legacy` calendar.
- Provenance: every exported node exposes available lineage. Exact keys/dates are required for complete provenance and never fabricated; incomplete historical lineage is `partial_legacy` or `derived_from_partial_legacy`.
- Formation/lithology: finalized imports require source identity/name and depth value/unit/datum. Values are stored as supplied; no unknown-quality conversion is performed.
- Evidence: original `DailyReport.dailyReport` and `DailyReport.summary` remain intact. OperationBlock contains ordered source text, activity path, description, confidence, parser version, date/well context, and provenance.
- Candidate events: rule matches create only source-backed `EventCandidate`; Phase 0 creates no canonical Event.
- Exports: wells, reports, formation/lithology, operation blocks, candidates, and summary evidence require an exact valid non-excluded Well path and expose evidence plus available provenance.
- Readiness: Graph RAG is ready for later **read-only** OIL AI integration against this contract. It is not a canonical OIL AI database and is not an authority for canonical event promotion.
