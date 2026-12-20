"""Pydantic models for user-submitted drilling data."""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from graph_rag.wellcodes import normalize_wellcode


class WellInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    wellcode: str = Field(..., min_length=1, max_length=32, examples=["DEMO-001"])
    rig: Optional[str] = None
    contractor: Optional[str] = None
    area: Optional[str] = None
    location: Optional[str] = None
    well_type: Optional[str] = Field(None, alias="wellType")
    xutm: Optional[float] = None
    yutm: Optional[float] = None

    @field_validator("wellcode")
    @classmethod
    def normalize_wellcode(cls, value: str) -> str:
        return normalize_wellcode(value, required=True)


class DailyReportInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    wellcode: str = Field(..., min_length=1, max_length=32)
    date: str = Field(..., description="ISO date YYYY-MM-DD")
    summary: str = Field(..., min_length=10, description="Daily report text used for search")
    from_point: Optional[float] = Field(None, alias="fromPoint")
    to_point: Optional[float] = Field(None, alias="toPoint")
    morning_depth: Optional[float] = Field(None, alias="morningDepth")
    mud_type_name: Optional[str] = Field(None, alias="mudTypeName")
    mud_min_weight: Optional[float] = Field(None, alias="mudMinWeight")
    mud_max_weight: Optional[float] = Field(None, alias="mudMaxWeight")
    bit_type: Optional[str] = Field(None, alias="bitType", description="Human-readable bit type")
    bit_type_code: Optional[str] = Field(None, alias="bitTypeCode")

    @field_validator("wellcode")
    @classmethod
    def normalize_wellcode(cls, value: str) -> str:
        return normalize_wellcode(value, required=True)

    @field_validator("date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        text = value.strip()[:10]
        if len(text) != 10 or text[4] != "-" or text[7] != "-":
            raise ValueError("date must be YYYY-MM-DD")
        return text


class IngestSubmission(BaseModel):
    """Single well + daily report submission (typical web form)."""

    well: WellInput
    report: DailyReportInput
    generate_embedding: bool = True

    @model_validator(mode="after")
    def wellcodes_match(self):
        if self.report.wellcode != self.well.wellcode:
            raise ValueError("report.wellcode must match well.wellcode")
        return self


class BatchIngestRequest(BaseModel):
    """Bulk ingest — one well metadata row plus many daily reports."""

    well: WellInput
    reports: List[DailyReportInput] = Field(..., min_length=1, max_length=500)
    generate_embeddings: bool = True

    @model_validator(mode="after")
    def reports_match_well(self):
        for report in self.reports:
            if report.wellcode != self.well.wellcode:
                raise ValueError(f"report on {report.date} must use wellcode {self.well.wellcode}")
        return self


class IngestResult(BaseModel):
    status: str = "success"
    wellcode: str
    reports_ingested: int = 1
    embeddings_generated: int = 0
    dataset: str = ""
    message: str = ""
