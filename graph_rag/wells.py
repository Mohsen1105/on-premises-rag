"""Well code lookup for UI autocomplete."""

import re
from functools import lru_cache

from graph_rag.dataset_filter import active_dataset, well_dataset_filter
from graph_rag.neo4j_client import get_driver
from graph_rag.wellcodes import INVALID_WELLCODE_CYPHER_RE, normalize_wellcode

_WELL_CODE_PATTERN = re.compile(r"\b([A-Z]{2,4}-\d{3}[A-Z0-9]*)\b", re.IGNORECASE)


def search_well_codes(prefix: str = "", limit: int = 50) -> tuple[str, ...]:
    # Dataset is part of the cache key so demo sessions never see private wells.
    return _search_well_codes_cached(normalize_wellcode(prefix) or "", limit, active_dataset())


@lru_cache(maxsize=256)
def _search_well_codes_cached(prefix: str, limit: int, dataset: str) -> tuple[str, ...]:
    ds_clause, ds_params = well_dataset_filter("w")
    conditions = [
        "w.wellcode IS NOT NULL",
        "trim(w.wellcode) <> ''",
        "NOT w.wellcode =~ $invalid_wellcode_regex",
        "coalesce(w.excluded_from_crosswalk, false) = false",
    ]
    params: dict = {
        "limit": limit,
        "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE,
        **ds_params,
    }
    if prefix:
        conditions.append("toUpper(w.wellcode) STARTS WITH $prefix")
        params["prefix"] = prefix
    if ds_clause:
        conditions.append(ds_clause.lstrip(" AND "))
    where = f"WHERE {' AND '.join(conditions)}"

    with get_driver().session() as session:
        result = session.run(
            f"""
            MATCH (w:Well)
            {where}
            RETURN DISTINCT w.wellcode AS code
            ORDER BY code
            LIMIT $limit
            """,
            **params,
        )
        return tuple(record["code"] for record in result if record.get("code"))


def resolve_wellcode(code: str) -> str | None:
    """Return the canonical wellcode if it exists in the active dataset scope."""
    code = normalize_wellcode(code)
    if not code:
        return None
    return _resolve_wellcode_cached(code, active_dataset())


@lru_cache(maxsize=512)
def _resolve_wellcode_cached(code: str, dataset: str) -> str | None:
    clause = " AND w.dataset = $dataset" if dataset else ""
    params: dict = {"code": code, "invalid_wellcode_regex": INVALID_WELLCODE_CYPHER_RE}
    if dataset:
        params["dataset"] = dataset
    with get_driver().session() as session:
        row = session.run(
            f"""
            MATCH (w:Well {{wellcode: $code}})
            WHERE NOT w.wellcode =~ $invalid_wellcode_regex
              AND coalesce(w.excluded_from_crosswalk, false) = false{clause}
            RETURN w.wellcode AS code
            """,
            **params,
        ).single()
        if row and row.get("code"):
            return row["code"]
    return None


def extract_wellcode_from_text(text: str) -> str | None:
    """Find the first well code mentioned in natural language that exists in Neo4j."""
    if not text:
        return None
    for match in _WELL_CODE_PATTERN.finditer(text.upper()):
        resolved = resolve_wellcode(match.group(1))
        if resolved:
            return resolved
    return None


def effective_wellcode(question: str, filter_wellcode: str | None) -> str | None:
    """Sidebar filter wins; otherwise parse well code from the question."""
    if filter_wellcode:
        return resolve_wellcode(filter_wellcode) or normalize_wellcode(filter_wellcode)
    return extract_wellcode_from_text(question)


def clear_well_code_cache() -> None:
    _search_well_codes_cached.cache_clear()
    _resolve_wellcode_cached.cache_clear()
