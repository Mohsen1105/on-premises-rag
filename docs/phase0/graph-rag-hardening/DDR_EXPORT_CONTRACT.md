# DDR Export Contract for Graph RAG Phase 0

Contract version: `oil_ai_phase0_v1`.

## Export acceptance

Graph RAG accepts only a versioned export from corrected, read-only Drilling2 OIL AI views unless an operator deliberately supplies `--allow-legacy-export`. The directory must contain `ddr_export_manifest.json` with:

```json
{
  "contract_version": "oil_ai_phase0_v1",
  "source_database": "Drilling2",
  "read_only_views": true,
  "well_business_key": "WellCode",
  "well_source_key": "BaseForm.Id",
  "calendar_conversion_status": "passed",
  "unflagged_drilldate_fallback_count": 0
}
```

The exporter is `python -m pipeline.extract_from_rdbms --confirmed-corrected-views`. The confirmation flag is an operator assertion that upstream acceptance has passed; the loader independently validates the manifest and row contract.

## Files and required fields

| File | Required contract fields |
|---|---|
| `wells.csv` | `WellCode`, `BaseFormId` (the exported `BaseForm.Id`) |
| `general_data.csv` | `WellCode`, `SourceKey`, `GregorianDate`, `SourceDate`, `SourceCalendar`, `DateQualityStatus` |
| `remarks_summary.csv` | Same identity/date fields, plus source `DailyReport`/`Summary` text |
| `mud.csv` | Same identity/date fields |
| `bit.csv` | Same identity/date fields |
| `bit_types.csv` | `BitTypeCode` |
| `formation.csv` | Same identity/date fields plus `FormationSourceId`, `FormationName`, `LithologyName`, `DepthValue`, `DepthUnit`, `DepthDatum` |

`SourceKey` is the exact row identifier supplied by the corrected view. The loader never fabricates one.

## Row acceptance

- Normalize `WellCode` with the shared trim/uppercase/hyphen-preserving policy. Blank values and console-noise strings are quarantined.
- A finalized date row must have an ISO Gregorian date, nonempty source date and source calendar, and `DateQualityStatus` in `valid`, `verified`, or `converted_valid`.
- Missing, invalid, or unresolved dates are appended to a load-batch JSONL quarantine file and are not merged into the graph.
- A formation/lithology row additionally requires a matching non-excluded Well, exact source key, formation source identity/name, numeric source depth value, unit, and datum.
- Depth values are stored exactly as supplied in `source_depth_value`/`depthPoint`; no unit or datum conversion occurs.

## Explicit legacy override

`--allow-legacy-export` exists only for reviewed historical files. It permits an unversioned manifest, legacy `FieldName-WellNo` composition, and `legacy_unverified` dates. Such rows must carry `partial_legacy` provenance and must not claim exact source keys or source-calendar facts that were not preserved.
