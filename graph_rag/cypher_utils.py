import re

MAX_CYPHER_ROWS = 100


def strip_cypher(cypher: str) -> str:
    return cypher.replace("```cypher", "").replace("```", "").strip().rstrip(";")


def has_limit_clause(cypher: str) -> bool:
    return bool(re.search(r"\bLIMIT\b", cypher, re.IGNORECASE))


def apply_limit(cypher: str, limit: int) -> str:
    """Append LIMIT if the LLM did not include one."""
    cypher = strip_cypher(cypher)
    if has_limit_clause(cypher):
        return cypher
    cap = min(max(limit, 1), MAX_CYPHER_ROWS)
    return f"{cypher}\nLIMIT {cap}"


def count_subquery(cypher: str) -> str:
    """Count matching rows without returning them all."""
    inner = strip_cypher(cypher)
    inner = re.sub(r"\sLIMIT\s+\d+\s*$", "", inner, flags=re.IGNORECASE)
    parts = re.split(r"\bRETURN\b", inner, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return f"{parts[0]} RETURN count(*) AS total"
    return f"{inner} RETURN count(*) AS total"
