"""Parse CSV/Excel uploads into custom graph objects (registry-driven).

Every row MUST link to at least one existing node (WellCode + fDate for Formation,
or linkWellcode / linkReport* columns for other types).

Formation DDR columns (exact headers supported):
  WellCode, fDate, Serial, DepthPoint, FormationCode, FormationName, LithologyName
"""

from __future__ import annotations

import io
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from graph_rag.file_ingest import FileParseError, _build_lookup, _pick, _read_dataframe
from graph_rag.object_models import LinkInput, ObjectCreate, ObjectValidationError, validate_create
from graph_rag.object_schema import ObjectType, get_object_type
from graph_rag.wellcodes import normalize_wellcode

logger = logging.getLogger(__name__)

# Link column aliases — WellCode / fDate are standard DDR formation export headers
_WELL_LINK_ALIASES = [
    "linkwellcode", "link_wellcode", "wellcode_link", "targetwellcode", "wellcode",
]
_REPORT_WC_ALIASES = [
    "linkreportwellcode", "link_report_wellcode", "reportwellcode", "report_wellcode",
    "wellcode",  # DDR WellCode also identifies the daily report's well
]
_REPORT_DATE_ALIASES = ["linkreportdate", "link_report_date", "reportdate", "report_date", "fdate", "date"]
_EVENT_LINK_ALIASES = ["linkeventid", "link_event_id", "eventid", "event_id"]
_REL_TYPE_ALIASES = ["linkreltype", "link_rel_type", "reltype", "rel_type"]

# Extra property header aliases per label (DDR / legacy column names)
_LABEL_PROP_ALIASES: Dict[str, Dict[str, List[str]]] = {
    "Formation": {
        "formationCode": ["formationcode", "formation_code", "formcode", "code"],
        "formationName": ["formationname", "formation_name", "formlat", "formname", "name"],
        "lithology": ["lithologyname", "lithology_name", "litholat", "lithoname", "litho"],
        "depthPoint": ["depthpoint", "depth_point"],
        "serial": ["serial"],
        "date": ["fdate", "reportdate", "report_date"],
    },
}

# Exact CSV template header for Formation (matches DDR export)
FORMATION_DDR_HEADERS = [
    "WellCode", "fDate", "Serial", "DepthPoint",
    "FormationCode", "FormationName", "LithologyName",
]


def _read_objects_dataframe(filename: str, content: bytes) -> pd.DataFrame:
    """Read CSV/Excel; auto-detect tab-separated DDR exports; strip UTF-8 BOM."""
    name = (filename or "").lower()
    buffer = io.BytesIO(content)

    def _clean_columns(frame: pd.DataFrame) -> pd.DataFrame:
        frame = frame.fillna("")
        frame.columns = [str(c).strip().lstrip("\ufeff") for c in frame.columns]
        return frame

    if name.endswith((".xlsx", ".xlsm", ".xls")):
        df = _read_dataframe(filename, content)
        return _clean_columns(df)

    # Tab-separated DDR export (common from Excel copy/paste)
    first_line = content[:4096].decode("utf-8-sig", errors="replace")
    sep = "\t" if ("\t" in first_line and first_line.count("\t") >= first_line.count(",")) else ","
    buffer.seek(0)
    try:
        df = pd.read_csv(buffer, dtype=str, sep=sep, on_bad_lines="skip", encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001
        raise FileParseError(f"Could not read {filename!r}: {exc}") from exc
    if df.empty:
        raise FileParseError(f"{filename!r} contains no rows")
    return _clean_columns(df)


def _to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _prop_aliases(label: str, prop_name: str) -> List[str]:
    base = [prop_name, prop_name.lower(), _to_snake(prop_name)]
    extra = _LABEL_PROP_ALIASES.get(label, {}).get(prop_name, [])
    return list(dict.fromkeys(base + extra))


def _link_column_names() -> frozenset[str]:
    names = (
        _WELL_LINK_ALIASES + _REPORT_WC_ALIASES + _REPORT_DATE_ALIASES
        + _EVENT_LINK_ALIASES + _REL_TYPE_ALIASES
    )
    return frozenset(names)


def _normalize_serial(value: Optional[str]) -> str:
    if value is None or value == "":
        return ""
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].replace("-", "").isdigit():
        return text[:-2]
    return text


def _normalize_date(value: Optional[str]) -> Optional[str]:
    """Return YYYY-MM-DD or None if the value cannot be parsed."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if " " in text:
        text = text.split()[0]
    if "T" in text:
        text = text.split("T")[0]
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    try:
        parsed = pd.to_datetime(text, dayfirst=False, errors="coerce")
        if pd.isna(parsed):
            parsed = pd.to_datetime(text, dayfirst=True, errors="coerce")
        if not pd.isna(parsed):
            return parsed.strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        pass
    return None


def _formation_record_id(wellcode: str, fdate: str, serial: str) -> str:
    """Stable unique key for one DDR formation row: {WellCode}|{fDate}|{Serial}|"""
    return "|".join([
        normalize_wellcode(wellcode) or "",
        _normalize_date(fdate) or str(fdate or "").strip()[:10],
        _normalize_serial(serial),
        "",  # trailing segment → ends with |
    ])


def csv_template(label: str) -> str:
    """Generate a downloadable CSV header + example row for ``label``."""
    obj_type = get_object_type(label)
    if obj_type is None:
        raise FileParseError(f"Unknown object type {label!r}")

    if label == "Formation":
        header = FORMATION_DDR_HEADERS
        row = ["GS-004", "1929-07-28", "1", "1200.0", "FRM-001", "Asmari", "Limestone"]
        return ",".join(header) + "\n" + ",".join(row) + "\n"

    cols = [p.name for p in obj_type.properties if p.name != "recordId"]
    link_cols = ["linkWellcode", "linkReportWellcode", "linkReportDate", "linkEventId", "linkRelType"]
    header = cols + [c for c in link_cols if c not in cols]

    examples: Dict[str, Dict[str, str]] = {
        "Lesson": {
            "id": "L-001",
            "title": "Control losses in Asmari",
            "text": "Reduce mud weight before entering the fractured interval.",
            "category": "drilling",
            "severity": "high",
            "linkWellcode": "GS-004",
            "linkReportWellcode": "GS-004",
            "linkReportDate": "1929-07-28",
        },
        "Event": {
            "id": "E-001",
            "type": "losses",
            "text": "Partial losses while drilling 12-1/4 section.",
            "depth": "1500",
            "date": "2024-06-01",
            "severity": "medium",
            "linkWellcode": "GS-004",
            "linkReportWellcode": "GS-004",
            "linkReportDate": "1929-07-28",
        },
        "Document": {
            "id": "DOC-001",
            "title": "Well GS-004 completion report",
            "url": "https://example.local/reports/GS-004.pdf",
            "text": "Summary of completion operations.",
            "docType": "report",
            "linkWellcode": "GS-004",
        },
    }
    ex = examples.get(label, {obj_type.id_key: "EXAMPLE-1"})
    row = [ex.get(c, "") for c in header]
    return ",".join(header) + "\n" + ",".join(row) + "\n"


def _build_links(
    obj_type: ObjectType,
    lookup: Dict[str, str],
    row: pd.Series,
    rel_override: Optional[str],
) -> List[LinkInput]:
    links: List[LinkInput] = []
    used: set[Tuple[str, str]] = set()

    wellcode = _pick(row, lookup, _WELL_LINK_ALIASES)
    report_wc = _pick(row, lookup, _REPORT_WC_ALIASES) or wellcode
    report_date = _normalize_date(_pick(row, lookup, _REPORT_DATE_ALIASES))
    event_id = _pick(row, lookup, _EVENT_LINK_ALIASES)

    def add(rel_type: str, target_label: str, target_key: Dict[str, Any]) -> None:
        key = (rel_type, target_label)
        if key in used:
            return
        allowed = {(r.type, r.target_label) for r in obj_type.relationships}
        if (rel_type, target_label) not in allowed:
            return
        used.add(key)
        links.append(LinkInput(relType=rel_type, targetLabel=target_label, targetKey=target_key))

    if wellcode:
        normalized = normalize_wellcode(wellcode)
        well_rules = [r for r in obj_type.relationships if r.target_label == "Well"]
        if normalized and well_rules:
            rule = next((r for r in well_rules if r.type == rel_override), None) if rel_override else None
            rule = rule or well_rules[0]
            add(rule.type, "Well", {"wellcode": normalized})

    if report_wc and report_date:
        normalized_report_wc = normalize_wellcode(report_wc)
        report_rules = [r for r in obj_type.relationships if r.target_label == "DailyReport"]
        if normalized_report_wc and report_rules:
            rule = next((r for r in report_rules if r.type == rel_override), None) if rel_override else None
            rule = rule or report_rules[0]
            add(rule.type, "DailyReport", {
                "wellcode": normalized_report_wc,
                "date": report_date,
            })

    if event_id:
        event_rules = [r for r in obj_type.relationships if r.target_label == "Event"]
        if event_rules:
            rule = next((r for r in event_rules if r.type == rel_override), None) if rel_override else None
            rule = rule or event_rules[0]
            add(rule.type, "Event", {"id": event_id.strip()})

    return links


def _enrich_formation_row(
    raw_props: Dict[str, Any],
    lookup: Dict[str, str],
    row: pd.Series,
) -> Optional[str]:
    """Fill recordId and date from DDR columns. Returns error message or None."""
    wellcode = _pick(row, lookup, _WELL_LINK_ALIASES) or ""
    if not wellcode:
        return "missing WellCode"

    fdate_raw = _pick(row, lookup, _REPORT_DATE_ALIASES)
    fdate = _normalize_date(fdate_raw)
    serial = _normalize_serial(raw_props.get("serial") or _pick(row, lookup, ["serial"]))

    if not raw_props.get("formationCode"):
        return "missing FormationCode"
    if not raw_props.get("formationName"):
        raw_props["formationName"] = raw_props["formationCode"]

    raw_props["serial"] = serial
    if fdate:
        raw_props["date"] = fdate

    raw_props["recordId"] = _formation_record_id(wellcode, fdate or fdate_raw or "", serial)
    return None


def parse_objects_csv(label: str, filename: str, content: bytes) -> List[ObjectCreate]:
    """Parse a CSV/Excel file into validated ``ObjectCreate`` payloads."""
    obj_type = get_object_type(label)
    if obj_type is None:
        raise FileParseError(f"Unknown object type {label!r}")

    df = _read_objects_dataframe(filename, content)
    lookup = _build_lookup(list(df.columns))

    prop_maps: List[Tuple[str, List[str]]] = []
    for spec in obj_type.properties:
        if spec.name == "recordId" and label == "Formation":
            continue  # auto-generated from DDR columns
        prop_maps.append((spec.name, _prop_aliases(label, spec.name)))

    payloads: List[ObjectCreate] = []
    skipped = 0
    skip_reasons: List[str] = []
    for row_num, row in df.iterrows():
        rel_override = _pick(row, lookup, _REL_TYPE_ALIASES)
        raw_props: Dict[str, Any] = {}
        for prop_name, aliases in prop_maps:
            val = _pick(row, lookup, aliases)
            if val is not None and val != "":
                raw_props[prop_name] = val

        if label == "Formation":
            err = _enrich_formation_row(raw_props, lookup, row)
            if err:
                skipped += 1
                if len(skip_reasons) < 8:
                    skip_reasons.append(f"row {int(row_num) + 2}: {err}")
                continue

        if not raw_props.get(obj_type.id_key):
            skipped += 1
            if len(skip_reasons) < 8:
                skip_reasons.append(f"row {int(row_num) + 2}: missing {obj_type.id_key}")
            continue

        links = _build_links(obj_type, lookup, row, rel_override)
        if not links:
            skipped += 1
            if len(skip_reasons) < 8:
                skip_reasons.append(
                    f"row {int(row_num) + 2}: no link (need WellCode, or WellCode+fDate for DailyReport)"
                )
            continue
        try:
            payload = ObjectCreate(label=label, properties=raw_props, links=links)
            validate_create(payload)
            payloads.append(payload)
        except ObjectValidationError as exc:
            skipped += 1
            if len(skip_reasons) < 8:
                skip_reasons.append(f"row {int(row_num) + 2}: {exc}")
            continue

    if not payloads:
        hint = (
            "WellCode (and fDate for DailyReport link)"
            if label == "Formation"
            else "linkWellcode, or linkReportWellcode + linkReportDate"
        )
        cols = ", ".join(list(df.columns)[:12])
        detail = f" Columns in file: [{cols}]."
        if skip_reasons:
            detail += " Issues: " + "; ".join(skip_reasons)
        raise FileParseError(
            f"No valid {label} rows in {filename!r}. "
            f"Each row needs {obj_type.id_key!r} and at least one link ({hint}).{detail}"
        )
    if skipped:
        logger.info("Parsed %d %s row(s) from %s (%d skipped)", len(payloads), label, filename, skipped)
    return payloads
