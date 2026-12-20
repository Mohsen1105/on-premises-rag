"""Read-only OIL AI evidence contract for the Phase 2F query router."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from graph_rag.oilai_read import list_oilai_daily_report_summary_evidence
from graph_rag.wellcodes import normalize_wellcode

CONTRACT_VERSION = "oilai-read-evidence/v1"
SOURCE_INSTANCE = "graph-neo4j-production"
_EXPLICIT_UTC_SUFFIX = re.compile(r"(?:Z|[+-]00:00)$", re.IGNORECASE)


class OILAIReadEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4096)
    canonical_code: str = Field(min_length=1, max_length=128)
    from_utc: datetime
    to_utc: datetime
    limit: int = Field(ge=1, le=1000)
    read_only: Literal[True]
    response_contract: Literal[CONTRACT_VERSION]

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value

    @field_validator("from_utc", "to_utc", mode="before")
    @classmethod
    def require_explicit_utc_offset(cls, value: object) -> object:
        if isinstance(value, str) and not _EXPLICIT_UTC_SUFFIX.search(value.strip()):
            raise ValueError("from_utc and to_utc must explicitly use a UTC offset (Z or +00:00)")
        return value

    @model_validator(mode="after")
    def validate_scope(self) -> "OILAIReadEvidenceRequest":
        if self.from_utc.utcoffset() != timedelta(0) or self.to_utc.utcoffset() != timedelta(0):
            raise ValueError("from_utc and to_utc must explicitly use UTC")
        if self.to_utc <= self.from_utc:
            raise ValueError("to_utc must be later than from_utc")
        if self.to_utc - self.from_utc > timedelta(days=31):
            raise ValueError("the evidence window cannot exceed 31 days")
        if normalize_wellcode(self.canonical_code) is None:
            raise ValueError("canonical_code is not a valid well code")
        return self


class OILAIEvidenceCitation(BaseModel):
    reference: str
    source_key: str
    source_instance: str = SOURCE_INSTANCE
    evidence_kind: str
    report_date: str


class OILAIReadEvidenceResponse(BaseModel):
    response_contract: Literal[CONTRACT_VERSION] = CONTRACT_VERSION
    read_only: Literal[True] = True
    summary: str
    identity_quality: str
    unit_quality: str = "not_applicable"
    citations: list[OILAIEvidenceCitation]
    limitations: list[str]


def query_oilai_graph_evidence(request: OILAIReadEvidenceRequest) -> OILAIReadEvidenceResponse:
    """Return bounded source references; do not generate or mutate Graph data."""
    wellcode = normalize_wellcode(request.canonical_code, required=True)
    inclusive_end = request.to_utc - timedelta(microseconds=1)
    rows = list_oilai_daily_report_summary_evidence(
        wellcode=wellcode,
        date_from=request.from_utc.date().isoformat(),
        date_to=inclusive_end.date().isoformat(),
        limit=request.limit,
    )

    citations: list[OILAIEvidenceCitation] = []
    for row in rows:
        source_key = str(row.get("source_key") or "").strip()
        # The read query filters empty keys.  Keep this guard so an unexpected
        # source regression cannot be represented as a fabricated citation.
        if not source_key:
            continue
        report_date = str(row.get("date") or row.get("source_date") or "unknown-date")
        evidence_kind = str(row.get("evidence_kind") or "daily_report_summary")
        citations.append(
            OILAIEvidenceCitation(
                reference=f"GRAPH/{SOURCE_INSTANCE}/DailyReport/{source_key}",
                source_key=source_key,
                evidence_kind=evidence_kind,
                report_date=report_date,
            )
        )

    summary = (
        f"Returned {len(citations)} bounded derived Graph DailyReport source references "
        f"for {wellcode}."
    )
    return OILAIReadEvidenceResponse(
        summary=summary,
        identity_quality="derived_graph_wellcode",
        citations=citations,
        limitations=[
            "Graph DailyReport summaries are derived historical evidence, not the operational system of record.",
            "The Graph adapter does not create or promote a canonical Event.",
            "Only DailyReport rows with a preserved exact source_key are emitted as citations.",
            "DailyReport evidence is date-granular within the requested UTC window.",
        ],
    )
