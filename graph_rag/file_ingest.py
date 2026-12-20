"""Parse uploaded CSV/Excel files into drilling-graph input models.

Supports two entity files (fixed drilling schema):
  - "wells"   -> WellInput rows
  - "reports" -> DailyReportInput rows (with optional mud/bit columns)

Column matching is case-insensitive and accepts several common aliases so users
can upload data exported from different systems without renaming headers.
"""

from __future__ import annotations

import io
import logging
from typing import Any, Dict, List, Optional

import pandas as pd

from graph_rag.ingest_models import DailyReportInput, WellInput
from graph_rag.wellcodes import normalize_wellcode

logger = logging.getLogger(__name__)

WELL_COLUMNS = {
    "wellcode": ["wellcode", "well_code", "well", "wellname", "well_name", "name"],
    "rig": ["rig", "rigname", "rig_name", "rigid"],
    "contractor": ["contractor", "contractor_name", "company"],
    "area": ["area", "field", "block", "region"],
    "location": ["location", "site", "place"],
    "well_type": ["welltype", "well_type", "type"],
    "xutm": ["xutm", "x", "x_utm", "easting", "longitude", "lon"],
    "yutm": ["yutm", "y", "y_utm", "northing", "latitude", "lat"],
}

REPORT_COLUMNS = {
    "wellcode": ["wellcode", "well_code", "well", "wellname", "well_name"],
    "date": ["date", "fdate", "report_date", "reportdate", "day"],
    "summary": ["summary", "dailyreport", "daily_report", "report", "description", "remarks", "operations"],
    "from_point": ["frompoint", "from_point", "from", "depth_from", "startdepth"],
    "to_point": ["topoint", "to_point", "to", "depth_to", "enddepth"],
    "morning_depth": ["morningdepth", "morning_depth", "depth", "currentdepth"],
    "mud_type_name": ["mudtypename", "mud_type", "mudtype", "mud"],
    "mud_min_weight": ["mudminweight", "mud_min_weight", "minweight", "min_mud_weight"],
    "mud_max_weight": ["mudmaxweight", "mud_max_weight", "maxweight", "max_mud_weight"],
    "bit_type": ["bittype", "bit_type", "bit"],
    "bit_type_code": ["bittypecode", "bit_type_code", "bitcode"],
}


class FileParseError(ValueError):
    """Raised when an uploaded file cannot be parsed into the expected schema."""


def _read_dataframe(filename: str, content: bytes) -> pd.DataFrame:
    name = (filename or "").lower()
    buffer = io.BytesIO(content)
    try:
        if name.endswith((".xlsx", ".xlsm", ".xls")):
            df = pd.read_excel(buffer, dtype=str, engine="openpyxl")
        else:
            df = pd.read_csv(buffer, dtype=str, on_bad_lines="skip")
    except Exception as exc:  # noqa: BLE001
        raise FileParseError(f"Could not read {filename!r}: {exc}") from exc
    if df.empty:
        raise FileParseError(f"{filename!r} contains no rows")
    df = df.fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _build_lookup(columns: List[str]) -> Dict[str, str]:
    """Map normalized header -> actual header name."""
    return {str(c).strip().lower().replace(" ", "").replace("-", "_"): c for c in columns}


def _pick(row: pd.Series, lookup: Dict[str, str], aliases: List[str]) -> Optional[str]:
    for alias in aliases:
        key = alias.lower().replace(" ", "").replace("-", "_")
        actual = lookup.get(key)
        if actual is not None:
            value = str(row.get(actual, "")).strip()
            if value:
                return value
    return None


def _to_float(value: Optional[str]) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def parse_wells(filename: str, content: bytes) -> List[WellInput]:
    df = _read_dataframe(filename, content)
    lookup = _build_lookup(list(df.columns))
    wells: List[WellInput] = []
    seen = set()
    for _, row in df.iterrows():
        wellcode = _pick(row, lookup, WELL_COLUMNS["wellcode"])
        if not wellcode:
            continue
        code = normalize_wellcode(wellcode)
        if not code:
            continue
        if code in seen:
            continue
        seen.add(code)
        wells.append(
            WellInput.model_validate(
                {
                    "wellcode": code,
                    "rig": _pick(row, lookup, WELL_COLUMNS["rig"]),
                    "contractor": _pick(row, lookup, WELL_COLUMNS["contractor"]),
                    "area": _pick(row, lookup, WELL_COLUMNS["area"]),
                    "location": _pick(row, lookup, WELL_COLUMNS["location"]),
                    "wellType": _pick(row, lookup, WELL_COLUMNS["well_type"]),
                    "xutm": _to_float(_pick(row, lookup, WELL_COLUMNS["xutm"])),
                    "yutm": _to_float(_pick(row, lookup, WELL_COLUMNS["yutm"])),
                }
            )
        )
    if not wells:
        raise FileParseError(
            f"No wells found in {filename!r}. Expected a 'wellcode' column."
        )
    return wells


def parse_reports(
    filename: str, content: bytes, default_wellcode: Optional[str] = None
) -> List[DailyReportInput]:
    df = _read_dataframe(filename, content)
    lookup = _build_lookup(list(df.columns))
    reports: List[DailyReportInput] = []
    skipped = 0
    for _, row in df.iterrows():
        wellcode = _pick(row, lookup, REPORT_COLUMNS["wellcode"]) or default_wellcode
        date = _pick(row, lookup, REPORT_COLUMNS["date"])
        summary = _pick(row, lookup, REPORT_COLUMNS["summary"])
        if not (wellcode and date and summary):
            skipped += 1
            continue
        try:
            reports.append(
                DailyReportInput.model_validate(
                    {
                        "wellcode": normalize_wellcode(wellcode, required=True),
                        "date": date.strip()[:10],
                        "summary": summary.strip(),
                        "fromPoint": _to_float(_pick(row, lookup, REPORT_COLUMNS["from_point"])),
                        "toPoint": _to_float(_pick(row, lookup, REPORT_COLUMNS["to_point"])),
                        "morningDepth": _to_float(_pick(row, lookup, REPORT_COLUMNS["morning_depth"])),
                        "mudTypeName": _pick(row, lookup, REPORT_COLUMNS["mud_type_name"]),
                        "mudMinWeight": _to_float(_pick(row, lookup, REPORT_COLUMNS["mud_min_weight"])),
                        "mudMaxWeight": _to_float(_pick(row, lookup, REPORT_COLUMNS["mud_max_weight"])),
                        "bitType": _pick(row, lookup, REPORT_COLUMNS["bit_type"]),
                        "bitTypeCode": _pick(row, lookup, REPORT_COLUMNS["bit_type_code"]),
                    }
                )
            )
        except Exception:  # noqa: BLE001 - skip invalid rows, keep going
            skipped += 1
            continue
    if not reports:
        raise FileParseError(
            f"No valid reports in {filename!r}. Expected 'wellcode', 'date', and 'summary' columns "
            "(date as YYYY-MM-DD, summary at least 10 characters)."
        )
    if skipped:
        logger.info("Parsed %d reports from %s (%d rows skipped)", len(reports), filename, skipped)
    return reports


WELLS_TEMPLATE = (
    "wellcode,rig,contractor,area,location,wellType,xutm,yutm\n"
    "DEMO-001,Rig-12,Acme Drilling,North Field,Pad A,Vertical,512345.6,3987654.3\n"
    "DEMO-002,Rig-7,Acme Drilling,South Field,Pad B,Deviated,514000.0,3985000.0\n"
)

REPORTS_TEMPLATE = (
    "wellcode,date,summary,fromPoint,toPoint,morningDepth,mudTypeName,mudMinWeight,mudMaxWeight,bitType\n"
    "DEMO-001,2025-06-01,Drilled 12-1/4 inch section from surface; mud weight stable; no NPT.,0,1500,1500,WBM,1.05,1.10,PDC\n"
    "DEMO-001,2025-06-02,Continued drilling 12-1/4 inch; minor losses controlled with LCM.,1500,2100,2100,WBM,1.10,1.18,PDC\n"
)


# ---------------------------------------------------------------------------
# Generic entity ingestion (all remaining graph node types)
# ---------------------------------------------------------------------------
# Each spec maps normalized field names -> accepted header aliases. Fields whose
# name is in NUMERIC_FIELDS are coerced to float; DATE_FIELDS are trimmed to
# YYYY-MM-DD. "required" fields must be present or the row is skipped.

NUMERIC_FIELDS = {
    "minWeight", "maxWeight", "viscosity", "fromPoint", "toPoint",
    "morningDepth", "depthPoint", "xutm", "yutm",
}
DATE_FIELDS = {"date"}

ENTITY_SPECS: dict = {
    "mud": {
        "label": "MudProperties",
        "required": ["wellcode", "date"],
        "columns": {
            "wellcode": ["wellcode", "well_code", "well"],
            "date": ["date", "fdate", "report_date"],
            "mudTypeName": ["mudtypename", "mud_type", "mudtype", "mud"],
            "minWeight": ["minweight", "min_weight", "mudminweight"],
            "maxWeight": ["maxweight", "max_weight", "mudmaxweight"],
            "viscosity": ["viscosity", "visc"],
        },
    },
    "bits": {
        "label": "BitRecord",
        "required": ["wellcode", "date"],
        "columns": {
            "wellcode": ["wellcode", "well_code", "well"],
            "date": ["date", "fdate", "report_date"],
            "BitTypeCode": ["bittypecode", "bit_type_code", "bitcode", "code"],
            "bitName": ["bitname", "bit_name", "name"],
            "bitType": ["bittype", "bit_type", "bit"],
            "BitSizeCode": ["bitsizecode", "bit_size_code", "bitsize", "size"],
            "fromPoint": ["frompoint", "from_point", "from"],
            "toPoint": ["topoint", "to_point", "to"],
        },
    },
    "bittypes": {
        "label": "BitType",
        "required": ["code"],
        "columns": {
            "code": ["code", "bittypecode", "bit_type_code", "bitcode"],
            "bitName": ["bitname", "bit_name", "name"],
            "description": ["description", "desc", "details"],
            "bitType": ["bittype", "bit_type", "type"],
        },
    },
    "rigs": {
        "label": "Rig",
        "required": ["rigId"],
        "columns": {
            "rigId": ["rigid", "rig_id", "rig", "name", "rigname"],
        },
    },
    "contractors": {
        "label": "Contractor",
        "required": ["name"],
        "columns": {
            "name": ["name", "contractor", "contractor_name"],
            "companyName": ["companyname", "company_name", "company"],
        },
    },
    "areas": {
        "label": "Area",
        "required": ["name"],
        "columns": {
            "name": ["name", "area", "field", "block", "region"],
        },
    },
    "formations": {
        "label": "Formation",
        "required": ["recordId"],
        "columns": {
            "recordId": ["recordid", "record_id", "id"],
            "formationCode": ["formationcode", "formation_code", "code"],
            "formationName": ["formationname", "formation_name", "name", "formation"],
            "lithology": ["lithology", "litho", "rocktype"],
            "depthPoint": ["depthpoint", "depth_point", "depth"],
            "date": ["date", "fdate"],
            "wellcode": ["wellcode", "well_code", "well"],
        },
    },
}

_UPPERCASE_FIELDS = {"wellcode"}


def parse_entity(kind: str, filename: str, content: bytes) -> List[dict]:
    """Parse a CSV/Excel upload into normalized dict rows for a graph node type."""
    spec = ENTITY_SPECS.get(kind)
    if not spec:
        raise FileParseError(f"Unknown object type: {kind!r}")

    df = _read_dataframe(filename, content)
    lookup = _build_lookup(list(df.columns))
    rows: List[dict] = []
    for _, row in df.iterrows():
        record: dict = {}
        for field, aliases in spec["columns"].items():
            value = _pick(row, lookup, aliases)
            if field in NUMERIC_FIELDS:
                record[field] = _to_float(value)
            elif field in DATE_FIELDS:
                record[field] = value.strip()[:10] if value else None
            elif value and field in _UPPERCASE_FIELDS:
                record[field] = normalize_wellcode(value)
            else:
                record[field] = value.strip() if isinstance(value, str) else value
        if any(record.get(req) in (None, "") for req in spec["required"]):
            continue
        rows.append(record)

    if not rows:
        req = ", ".join(spec["required"])
        raise FileParseError(
            f"No valid {spec['label']} rows in {filename!r}. Required column(s): {req}."
        )
    return rows


ENTITY_TEMPLATES: dict = {
    "mud.csv": (
        "wellcode,date,mudTypeName,minWeight,maxWeight,viscosity\n"
        "DEMO-001,2025-06-01,WBM,1.05,1.10,45\n"
        "DEMO-001,2025-06-02,WBM,1.10,1.18,48\n"
    ),
    "bits.csv": (
        "wellcode,date,BitTypeCode,bitName,bitType,BitSizeCode,fromPoint,toPoint\n"
        "DEMO-001,2025-06-01,PDC-01,SmithBit MDi516,PDC,12.25,0,1500\n"
        "DEMO-001,2025-06-02,PDC-01,SmithBit MDi516,PDC,12.25,1500,2100\n"
    ),
    "bittypes.csv": (
        "code,bitName,description,bitType\n"
        "PDC-01,SmithBit MDi516,5-blade 16mm PDC,PDC\n"
        "TRI-01,Reed HP53,Tungsten carbide insert,Roller cone\n"
    ),
    "rigs.csv": (
        "rigId\n"
        "Rig-12\n"
        "Rig-7\n"
    ),
    "contractors.csv": (
        "name,companyName\n"
        "Acme Drilling,Acme Group\n"
        "BetaWell Services,Beta Holdings\n"
    ),
    "areas.csv": (
        "name\n"
        "North Field\n"
        "South Field\n"
    ),
    "formations.csv": (
        "recordId,formationName,lithology,depthPoint,wellcode,date\n"
        "F-DEMO-001-1,Asmari,Limestone,1450,DEMO-001,2025-06-01\n"
        "F-DEMO-001-2,Pabdeh,Shale,2050,DEMO-001,2025-06-02\n"
    ),
}


def all_templates() -> dict:
    """All downloadable CSV templates keyed by filename."""
    return {"wells.csv": WELLS_TEMPLATE, "reports.csv": REPORTS_TEMPLATE, **ENTITY_TEMPLATES}
