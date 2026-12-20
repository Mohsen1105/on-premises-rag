"""Finalized, read-only DDR export contract for Graph RAG Phase 0."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping

DDR_EXPORT_CONTRACT_VERSION = "oil_ai_phase0_v1"
DDR_EXPORT_MANIFEST = "ddr_export_manifest.json"
VALID_DATE_QUALITY_STATUSES = frozenset({"valid", "verified", "converted_valid"})


class DDRContractError(ValueError):
    """Raised when an export is unsafe or incomplete for finalized ingestion."""


@dataclass(frozen=True)
class ContractDate:
    gregorian_date: str | None
    source_date: str | None
    source_calendar: str | None
    date_quality_status: str
    rejection_reason: str | None = None

    @property
    def accepted(self) -> bool:
        return self.rejection_reason is None and self.gregorian_date is not None


def _value(row: Mapping[str, Any], *names: str) -> str:
    for name in names:
        raw = row.get(name)
        if raw is None:
            continue
        text = str(raw).strip()
        if text and text.lower() not in {"nan", "none", "null"}:
            return text
    return ""


def parse_contract_date(row: Mapping[str, Any], *, allow_legacy: bool = False) -> ContractDate:
    """Validate and separate source-calendar and Gregorian date values.

    Finalized rows must carry an explicit, accepted ``date_quality_status``.
    Legacy files are only accepted when a caller deliberately opts in; those
    dates remain marked ``legacy_unverified`` rather than being declared valid.
    """

    gregorian = _value(row, "GregorianDate", "gregorian_date", "fDate", "date")[:10]
    source_date = _value(row, "SourceDate", "source_date") or None
    source_calendar = _value(row, "SourceCalendar", "source_calendar") or None
    quality = _value(row, "DateQualityStatus", "date_quality_status").lower()

    if not quality:
        if not allow_legacy:
            return ContractDate(
                gregorian or None,
                source_date,
                source_calendar,
                "missing",
                "missing_date_quality_status",
            )
        quality = "legacy_unverified"
        source_calendar = source_calendar or "unknown_legacy"

    if not gregorian:
        return ContractDate(None, source_date, source_calendar, quality, "missing_gregorian_date")
    try:
        date.fromisoformat(gregorian)
    except ValueError:
        return ContractDate(
            gregorian,
            source_date,
            source_calendar,
            quality,
            "invalid_gregorian_date",
        )

    if not allow_legacy and quality not in VALID_DATE_QUALITY_STATUSES:
        return ContractDate(
            gregorian,
            source_date,
            source_calendar,
            quality,
            f"date_quality_status_{quality or 'missing'}",
        )
    if not allow_legacy and not source_date:
        return ContractDate(
            gregorian,
            None,
            source_calendar,
            quality,
            "missing_source_date",
        )
    if not allow_legacy and not source_calendar:
        return ContractDate(
            gregorian,
            source_date,
            None,
            quality,
            "missing_source_calendar",
        )
    return ContractDate(gregorian, source_date, source_calendar, quality)


def validate_export_manifest(import_dir: Path, *, allow_legacy: bool = False) -> dict:
    """Validate that an export came from corrected, read-only Drilling2 views."""

    path = import_dir / DDR_EXPORT_MANIFEST
    if not path.exists():
        if allow_legacy:
            return {
                "contract_version": "legacy_unversioned",
                "source_database": "unknown_legacy",
                "legacy_override": True,
            }
        raise DDRContractError(
            f"Missing {path}. Finalized DDR ingestion requires a versioned export manifest; "
            "use --allow-legacy-export only for an explicitly reviewed historical file."
        )

    manifest = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        "contract_version": DDR_EXPORT_CONTRACT_VERSION,
        "source_database": "Drilling2",
        "well_business_key": "WellCode",
        "well_source_key": "BaseForm.Id",
        "calendar_conversion_status": "passed",
    }
    errors = [
        f"{key}={manifest.get(key)!r} (expected {value!r})"
        for key, value in expected.items()
        if manifest.get(key) != value
    ]
    if int(manifest.get("unflagged_drilldate_fallback_count", -1)) != 0:
        errors.append("unflagged_drilldate_fallback_count must be 0")
    if manifest.get("read_only_views") is not True:
        errors.append("read_only_views must be true")
    if errors:
        raise DDRContractError("Unsafe DDR export manifest: " + "; ".join(errors))
    return manifest
