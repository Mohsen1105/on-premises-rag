from __future__ import annotations

import json

import pandas as pd
import pytest

from graph_rag.data_quality import QUALITY_CHECKS
from graph_rag.ddr_contract import (
    DDR_EXPORT_MANIFEST,
    DDRContractError,
    parse_contract_date,
    validate_export_manifest,
)
from graph_rag.operation_extraction import extract_event_candidates, extract_operation_blocks
from graph_rag.wellcodes import compose_ddr_wellcode, normalize_wellcode
from pipeline.load_graph import _extract_wellcode, load_remarks_lookup


def test_normalize_wellcode_trims_uppercases_and_preserves_hyphen():
    assert normalize_wellcode("  aj-182  ") == "AJ-182"
    assert normalize_wellcode("RR-001EXP") == "RR-001EXP"
    assert normalize_wellcode("MN-499") == "MN-499"
    assert normalize_wellcode("AB-402WO1") == "AB-402WO1"
    assert normalize_wellcode("  mn-499  ") == "MN-499"


def test_normalize_wellcode_rejects_sql_console_noise():
    assert normalize_wellcode("(6306 rows affected)") is None
    assert normalize_wellcode("COMPLETION TIME: 2025-11-07T11:37:47.8770515+03:30") is None
    assert normalize_wellcode("Commands completed successfully.") is None
    assert normalize_wellcode("Command(s) completed successfully.") is None
    assert normalize_wellcode("(1 row(s) affected)") is None
    assert normalize_wellcode("Changed database context to 'Drilling2'.") is None
    assert normalize_wellcode("Msg 208, Level 16, State 1") is None
    assert normalize_wellcode("SQL Server Execution Times: CPU time = 0 ms") is None
    with pytest.raises(ValueError):
        normalize_wellcode("(6306 rows affected)", required=True)


def test_compose_ddr_wellcode_from_field_and_well_no():
    assert compose_ddr_wellcode(" aj ", " 081wo5 ") == "AJ-081WO5"


def test_loader_prefers_persisted_wellcode_business_key():
    row = pd.Series({"FieldName": "az", "WellNo": "030wo2", "WellCode": "mn-499"})
    normalized, source = _extract_wellcode(row)
    assert normalized == "MN-499"
    assert source == "mn-499"


def test_loader_only_composes_field_and_number_in_explicit_legacy_mode():
    row = pd.Series({"FieldName": "az", "WellNo": "030wo2"})
    assert _extract_wellcode(row) == (None, "")
    assert _extract_wellcode(row, allow_legacy_export=True) == ("AZ-030WO2", "AZ-030WO2")


def test_finalized_date_contract_rejects_unresolved_and_keeps_source_calendar():
    accepted = parse_contract_date(
        {
            "GregorianDate": "2025-01-02",
            "SourceDate": "1403-10-13",
            "SourceCalendar": "Solar Hijri",
            "DateQualityStatus": "valid",
        }
    )
    assert accepted.accepted is True
    assert accepted.source_date == "1403-10-13"
    assert accepted.gregorian_date == "2025-01-02"
    assert parse_contract_date(
        {"GregorianDate": "2025-01-02", "DateQualityStatus": "unresolved"}
    ).accepted is False
    assert parse_contract_date(
        {
            "GregorianDate": "2025-01-02",
            "SourceDate": "1403-10-13",
            "DateQualityStatus": "valid",
        }
    ).rejection_reason == "missing_source_calendar"


def test_finalized_manifest_and_required_remarks_file(tmp_path):
    manifest = {
        "contract_version": "oil_ai_phase0_v1",
        "source_database": "Drilling2",
        "well_business_key": "WellCode",
        "well_source_key": "BaseForm.Id",
        "calendar_conversion_status": "passed",
        "unflagged_drilldate_fallback_count": 0,
        "read_only_views": True,
    }
    (tmp_path / DDR_EXPORT_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    assert validate_export_manifest(tmp_path)["contract_version"] == "oil_ai_phase0_v1"
    with pytest.raises(FileNotFoundError):
        load_remarks_lookup(tmp_path)

    manifest["calendar_conversion_status"] = "failed"
    (tmp_path / DDR_EXPORT_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DDRContractError):
        validate_export_manifest(tmp_path)


def test_operation_blocks_and_event_candidates_are_source_backed():
    blocks = extract_operation_blocks(
        "MT: Cont RIH to BTM; Tight hole with high torque; 8-10 BPH loss till MN.",
        "az-136wo1",
        "2014-08-12",
    )
    assert len(blocks) == 3
    assert blocks[0]["wellcode"] == "AZ-136WO1"
    assert blocks[0]["source_text"].startswith("MT:")
    assert any("Tripping" in block["activity_path"] for block in blocks)

    candidates = extract_event_candidates(blocks)
    event_types = {candidate["event_type_candidate"] for candidate in candidates}
    assert "tight_hole_or_torque" in event_types
    assert "lost_circulation" in event_types
    assert all(candidate["canonical_status"] == "candidate" for candidate in candidates)
    assert all(candidate["is_candidate"] is True for candidate in candidates)
    assert all(candidate["matched_rules"] for candidate in candidates)


def test_production_operation_details_format_preserves_block_evidence():
    source = (
        "Operation Details: Waiting/Contractor Waiting/Rig Accessory "
        "# Description: CONTRACTOR WAITING DUE TO LACK OF AIR TONG ### "
        "Operation Details: Drilling/Drilling Time # Description: DRILLING WITH 3 BPH LOSSES ###"
    )
    blocks = extract_operation_blocks(source, "ab-402wo1", "2024-09-22")
    assert len(blocks) == 2
    assert blocks[0]["activity_path"] == "Waiting/Contractor Waiting/Rig Accessory"
    assert blocks[0]["source_text"].startswith("Operation Details:")
    assert blocks[0]["block_order"] == 0
    assert "###" not in blocks[0]["source_text"]
    candidates = extract_event_candidates(blocks)
    assert {candidate["event_type_candidate"] for candidate in candidates} >= {
        "waiting_or_delay",
        "lost_circulation",
    }


def test_quality_checks_cover_acceptance_rules():
    names = {check.name for check in QUALITY_CHECKS}
    assert "no_bogus_wellcodes" in names
    assert "unique_well_wellcode" in names
    assert "daily_reports_have_valid_wellcode" in names
    assert "daily_reports_link_to_matching_well" in names
    assert "provenance_required_fields" in names
    assert "operation_blocks_present_when_reports_support_them" in names
    assert "event_candidates_are_source_backed" in names


def test_oilai_export_query_builders(monkeypatch):
    from graph_rag import oilai_read

    calls = []

    def fake_rows(cypher, params):
        calls.append((cypher, params))
        return [{"ok": True}]

    monkeypatch.setattr(oilai_read, "_rows", fake_rows)

    assert oilai_read.list_oilai_wells(limit=1) == [{"ok": True}]
    assert oilai_read.list_oilai_daily_reports(wellcode=" aj-182 ", limit=1) == [{"ok": True}]
    assert oilai_read.list_oilai_formation_facts(limit=1) == [{"ok": True}]
    assert oilai_read.list_oilai_operation_blocks(q="loss", limit=1) == [{"ok": True}]
    assert oilai_read.list_oilai_event_candidates(event_type="loss", limit=1) == [{"ok": True}]
    assert oilai_read.list_oilai_knowledge_evidence(q="stuck", limit=1) == [{"ok": True}]

    joined = "\n".join(cypher for cypher, _ in calls)
    assert "OperationBlock" in joined
    assert "EventCandidate" in joined
    assert "daily_report_summary" in joined
    assert any(params.get("wellcode") == "AJ-182" for _, params in calls)
    assert "excluded_from_crosswalk" in joined
    assert "HAS_DAILY_REPORT" in joined
