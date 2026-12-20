"""Canonical ``Well.wellcode`` handling for every graph entry point.

The Python normalizer and the Cypher regex below intentionally describe the
same rejection policy.  Neo4j cannot call the Python function, so query/export
surfaces import :data:`INVALID_WELLCODE_CYPHER_RE` instead of maintaining
local, narrower copies of the policy.
"""

from __future__ import annotations

import math
import re
from typing import Any

# SQL clients emit several non-data lines when results are copied to a file.
# Keep this deliberately anchored so a legitimate code is never rejected just
# because it contains a word such as "completion".
INVALID_WELLCODE_CYPHER_RE = (
    r"(?i)^\s*(?:"
    r"\(?\s*\d+\s+row(?:s|\(s\))?\s+affected\s*\)?"
    r"|completion\s+time\s*:.*"
    r"|(?:command(?:s|\(s\))?|quer(?:y|ies)|batch(?:es)?)\s+"
    r"(?:completed|executed|finished)(?:\s+successfully)?[.!]?"
    r"|(?:execution|elapsed)\s+time\s*:.*"
    r"|sql\s+server\s+(?:parse\s+and\s+compile\s+time|execution\s+times?)\s*:?.*"
    r"|changed\s+database\s+context\s+to\s+.*"
    r"|msg\s+\d+\s*,\s*level\s+\d+.*"
    r")\s*$"
)
SQL_CONSOLE_NOISE_RE = re.compile(INVALID_WELLCODE_CYPHER_RE, re.IGNORECASE)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _invalid(reason: str, required: bool) -> None:
    if required:
        raise ValueError(reason)
    return None


def normalize_wellcode(value: Any, *, required: bool = False) -> str | None:
    """Normalize the business well key used by ``Well.wellcode``.

    Rules:
    - trim leading/trailing whitespace,
    - uppercase letters,
    - preserve hyphenated DDR key shape such as ``FieldName-WellNo``,
    - reject SQL console output such as row counts, completion timestamps, and
      command-completion messages.
    """
    if value is None:
        return _invalid("wellcode is required", required)
    if isinstance(value, float) and math.isnan(value):
        return _invalid("wellcode is required", required)

    text = str(value).strip()
    if not text:
        return _invalid("wellcode is required", required)

    normalized = text.upper()
    if SQL_CONSOLE_NOISE_RE.match(normalized):
        return _invalid("wellcode looks like SQL console output", required)
    if _CONTROL_CHARS_RE.search(normalized):
        return _invalid("wellcode contains control characters", required)

    return normalized


def compose_ddr_wellcode(field_name: Any, well_no: Any, *, required: bool = False) -> str | None:
    """Build the DDR well key from ``FieldName + '-' + WellNo`` when available."""
    def component(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, float) and math.isnan(value):
            return ""
        text = str(value).strip()
        return "" if text.lower() in {"nan", "none", "null"} else text

    field = component(field_name)
    number = component(well_no)
    if field and number:
        return normalize_wellcode(f"{field}-{number}", required=required)
    if required:
        raise ValueError("FieldName and WellNo are required to compose a DDR wellcode")
    return None
