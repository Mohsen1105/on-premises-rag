"""Extract source-backed operation blocks and event evidence from DDR text."""

from __future__ import annotations

import re
from typing import Iterable

from graph_rag.wellcodes import normalize_wellcode

PARSER_VERSION = "operation_blocks_v2"
EVENT_RULE_VERSION = "event_candidate_rules_v1"
MAX_BLOCKS_PER_REPORT = 80

_DDR_OPERATION_BLOCK_RE = re.compile(
    r"Operation\s+Details\s*:\s*(?P<activity_path>.*?)\s*"
    r"#\s*Description\s*:\s*(?P<description>.*?)"
    r"(?=\s*###|\Z)",
    re.IGNORECASE | re.DOTALL,
)

_SECTION_RE = re.compile(
    r"(?i)(?<![A-Z0-9])"
    r"(M\.?\s*T\.?|REQ\.?|REC\.?|O/?S\.?|M\.?\s*M\.?\s*S\.?|NOTE|NPT|SAFETY|OPS|D)\s*:"
)

_SECTION_PATHS = {
    "D": "Operations/Day Tour",
    "MT": "Operations/Morning Tour",
    "OPS": "Operations",
    "REQ": "Materials/Requested",
    "REC": "Materials/Received",
    "OS": "Materials/Outstanding",
    "MMS": "Materials/Stock",
    "NOTE": "Evidence/Note",
    "NPT": "Evidence/NPT",
    "SAFETY": "Evidence/Safety",
}

_ACTIVITY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(DRLG|DRILL(?:ED|ING)?|WASH\s*&\s*REAM|W&R)\b", "Drilling"),
    (r"\b(RIH|POH|POOH|TRIP|PULL\s+OUT|PULL\s+BACK|RUN\s+IN)\b", "Tripping"),
    (r"\b(CIRC|CIRCULAT|MUD|PILL|LCM|LOSS(?:ES)?|GAIN)\b", "Circulation/Mud"),
    (r"\b(CMT|CEMENT|SQUEEZE|PLUG)\b", "Cementing"),
    (r"\b(LOG|LOGGING|WIRELINE)\b", "Logging"),
    (r"\b(FISH|FISHING|TAP|MILL|JAR)\b", "Fishing/Milling"),
    (r"\b(BOP|WELL\s*HEAD|PRESS|KILL\s+LINE|TEST)\b", "Well Control/Testing"),
    (r"\b(RIG\s*MOVE|RIG\s*UP|RIG\s*DOWN|MOVE)\b", "Rig Move"),
    (r"\b(REPAIR|FAILURE|WAIT|W/O|STANDBY|DELAY)\b", "Delay/Repair"),
    (r"\b(CORE|CORING)\b", "Coring"),
)

_EVENT_PATTERNS: tuple[dict, ...] = (
    {
        "rule_id": "stuck_pipe_terms_v1",
        "family": "drilling_dysfunction",
        "type": "stuck_pipe",
        "confidence": 0.92,
        "patterns": (r"\bSTUCK\s+PIPE\b", r"\bSTUCK\b", r"\bOVER\s*PULL\b"),
    },
    {
        "rule_id": "lost_circulation_terms_v1",
        "family": "fluid_loss",
        "type": "lost_circulation",
        "confidence": 0.88,
        "patterns": (
            r"\bLOST\s+CIRC(?:ULATION)?\b",
            r"\bCOMPLETE\s+LOSS\b",
            r"\b(?:\d+(?:-\d+)?\s*)?BPH\s+LOSS(?:ES)?\b",
            r"\bLOSS(?:ES)?\b",
        ),
    },
    {
        "rule_id": "gas_pressure_terms_v1",
        "family": "well_control",
        "type": "gas_or_pressure",
        "confidence": 0.84,
        "patterns": (r"\bGAS\s+SHOW\b", r"\bKICK\b", r"\bWELL\s+PRESS\b", r"\bPRESSURE\s+CONTROL\b"),
    },
    {
        "rule_id": "equipment_failure_terms_v1",
        "family": "npt",
        "type": "equipment_failure",
        "confidence": 0.78,
        "patterns": (r"\bFAILURE\b", r"\bREPAIR\b", r"\bDOWN\s*TIME\b", r"\bNPT\b"),
    },
    {
        "rule_id": "waiting_delay_terms_v1",
        "family": "npt",
        "type": "waiting_or_delay",
        "confidence": 0.72,
        "patterns": (r"\bWAIT(?:ING)?\b", r"\bDELAY\b", r"\bSTANDBY\b", r"\bW/O\b"),
    },
    {
        "rule_id": "fishing_milling_terms_v1",
        "family": "fishing",
        "type": "fish_or_milling",
        "confidence": 0.76,
        "patterns": (r"\bFISH(?:ING)?\b", r"\bTAPER\s+TAP\b", r"\bMILL(?:ING)?\b", r"\bJAR\b"),
    },
    {
        "rule_id": "tight_hole_torque_terms_v1",
        "family": "hole_condition",
        "type": "tight_hole_or_torque",
        "confidence": 0.74,
        "patterns": (r"\bTIGHT\s+HOLE\b", r"\bHIGH\s+TORQUE\b", r"\bDRAG\b"),
    },
)


def _compact_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _canonical_section(raw: str | None) -> str:
    text = re.sub(r"[^A-Z/]", "", (raw or "OPS").upper())
    if text in {"MT", "M T"}:
        return "MT"
    if text in {"OS", "O/S"}:
        return "OS"
    if text in {"MMS", "M M S"}:
        return "MMS"
    return text or "OPS"


def _section_chunks(text: str) -> Iterable[tuple[str, str]]:
    matches = list(_SECTION_RE.finditer(text))
    if not matches:
        yield "OPS", text
        return

    if matches[0].start() > 0:
        yield "OPS", text[: matches[0].start()]

    for index, match in enumerate(matches):
        section = _canonical_section(match.group(1))
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield section, text[match.end() : end]


def _split_block_text(section_text: str) -> list[str]:
    pieces = re.split(r"[;\n\r]+", section_text)
    return [_compact_whitespace(piece.strip(" .\t")) for piece in pieces if _compact_whitespace(piece.strip(" .\t"))]


def _classify_activity(description: str, section: str) -> tuple[str, float]:
    section_path = _SECTION_PATHS.get(section, "Operations")
    upper = description.upper()
    for pattern, name in _ACTIVITY_PATTERNS:
        if re.search(pattern, upper):
            confidence = 0.82 if section != "OPS" else 0.74
            return f"{section_path}/{name}", confidence
    return section_path, 0.62 if section != "OPS" else 0.5


def extract_operation_blocks(
    daily_report: str | None,
    wellcode: str,
    date: str,
    *,
    source_wellcode: str | None = None,
    source_date: str | None = None,
) -> list[dict]:
    """Parse a DDR ``DailyReport.dailyReport`` string into evidence blocks."""
    source = (daily_report or "").strip()
    code = normalize_wellcode(wellcode)
    if not source or not code or not date:
        return []

    source_code = str(source_wellcode or wellcode).strip()
    source_date_value = None if source_date is None else str(source_date).strip()
    blocks: list[dict] = []

    # The production DDR evidence has a stable repeated structure.  Capture the
    # complete matched substring as evidence instead of reconstructing it, so
    # punctuation, spacing, and source wording remain auditable.
    structured_matches = list(_DDR_OPERATION_BLOCK_RE.finditer(source))
    if structured_matches:
        for index, match in enumerate(structured_matches[:MAX_BLOCKS_PER_REPORT]):
            activity_path = match.group("activity_path").strip()
            description = match.group("description").strip()
            if not activity_path or not description:
                continue
            source_text = match.group(0).strip()
            blocks.append(
                {
                    "id": f"OPBLOCK|{code}|{date}|{index:03d}",
                    "block_index": index,
                    "block_order": index,
                    "wellcode": code,
                    "date": date,
                    "source_wellcode": source_code,
                    "source_date": source_date_value,
                    "section": "OPERATION_DETAILS",
                    "activity_path": activity_path,
                    "description": description,
                    "source_text": source_text,
                    "evidence_text": source_text,
                    "confidence": 0.99,
                    "parser_version": PARSER_VERSION,
                }
            )
        return blocks

    for section, chunk in _section_chunks(source):
        for description in _split_block_text(chunk):
            if len(description) < 3:
                continue
            index = len(blocks)
            activity_path, confidence = _classify_activity(description, section)
            source_text = f"{section}: {description}" if section != "OPS" else description
            blocks.append(
                {
                    "id": f"OPBLOCK|{code}|{date}|{index:03d}",
                    "block_index": index,
                    "block_order": index,
                    "wellcode": code,
                    "date": date,
                    "source_wellcode": source_code,
                    "source_date": source_date_value,
                    "section": section,
                    "activity_path": activity_path,
                    "description": description,
                    "source_text": source_text,
                    "evidence_text": source_text,
                    "confidence": confidence,
                    "parser_version": PARSER_VERSION,
                }
            )
            if len(blocks) >= MAX_BLOCKS_PER_REPORT:
                return blocks
    return blocks


def extract_event_candidates(blocks: list[dict]) -> list[dict]:
    """Return non-canonical event candidates backed by operation-block evidence."""
    candidates: list[dict] = []
    for block in blocks:
        text = (block.get("source_text") or block.get("description") or "").upper()
        for spec in _EVENT_PATTERNS:
            matched_terms = []
            for pattern in spec["patterns"]:
                match = re.search(pattern, text)
                if match:
                    matched_terms.append(match.group(0))
            if not matched_terms:
                continue
            confidence = min(0.99, float(spec["confidence"]) + min(0.06, 0.02 * (len(matched_terms) - 1)))
            candidates.append(
                {
                    "id": (
                        f"EVTCAND|{block['wellcode']}|{block['date']}|"
                        f"{block['block_index']:03d}|{spec['type']}"
                    ),
                    "operation_block_id": block["id"],
                    "wellcode": block["wellcode"],
                    "date": block["date"],
                    "source_wellcode": block["source_wellcode"],
                    "source_date": block["source_date"],
                    "event_family_candidate": spec["family"],
                    "event_type_candidate": spec["type"],
                    "confidence": confidence,
                    "matched_terms": sorted(set(matched_terms)),
                    "matched_rules": [spec["rule_id"]],
                    "rule_version": EVENT_RULE_VERSION,
                    "source_text": block["source_text"],
                    "evidence_text": block["evidence_text"],
                    "is_candidate": True,
                    "canonical_status": "candidate",
                    "parser_version": PARSER_VERSION,
                }
            )
    return candidates
