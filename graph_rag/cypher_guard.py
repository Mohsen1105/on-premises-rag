"""Keep LLM-written Cypher to reading the graph.

Two layers: ``ensure_read_only_cypher`` refuses statements that could write, call procedures or reach
outside the graph, and ``read_session`` opens a Neo4j session in read access mode, which the server
enforces (a write in a read transaction fails with Neo.ClientError.Statement.AccessMode).
Use both for any Cypher a model wrote; hand-written queries in this package do not need them.
"""

from __future__ import annotations

import re

from neo4j import READ_ACCESS

from graph_rag.neo4j_client import get_driver

# String literals, backtick identifiers and comments are removed before the keyword check,
# so a question about "set casing" or a property named `set` is not mistaken for a clause.
_LITERALS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")
_COMMENTS = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)

# Clauses that change data, schema, users or the database, run procedures or subqueries in their own
# transactions, read files, or switch database. None appear in the read-only examples of prompts.py.
_FORBIDDEN_CLAUSES = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|ALTER|RENAME|GRANT|DENY|REVOKE|"
    r"CALL|LOAD|FOREACH|USE|START|STOP|TERMINATE|ENABLE|DISABLE|IMPORT|EXPORT)\b",
    re.IGNORECASE,
)
# APOC and dbms functions can be called without CALL; some of them run Cypher or touch files.
_FORBIDDEN_NAMESPACES = re.compile(r"\b(apoc|dbms|gds)\s*\.", re.IGNORECASE)


class UnsafeCypherError(ValueError):
    """The generated statement is not a single read-only query."""


def ensure_read_only_cypher(cypher: str) -> str:
    """Return the statement unchanged, or raise UnsafeCypherError."""
    text = (cypher or "").strip()
    if not text:
        raise UnsafeCypherError("The generated query is empty.")
    code = _COMMENTS.sub(" ", _LITERALS.sub("''", text))
    if ";" in code.rstrip().rstrip(";"):
        raise UnsafeCypherError("Only one statement is allowed.")
    clause = _FORBIDDEN_CLAUSES.search(code)
    if clause:
        raise UnsafeCypherError(f"The generated query uses {clause.group(1).upper()}, which is not allowed.")
    namespace = _FORBIDDEN_NAMESPACES.search(code)
    if namespace:
        raise UnsafeCypherError(f"The generated query calls {namespace.group(1).lower()}.*, which is not allowed.")
    if not re.search(r"\bRETURN\b", code, re.IGNORECASE):
        raise UnsafeCypherError("The generated query has no RETURN clause.")
    return cypher


def read_session():
    """A Neo4j session in read access mode."""
    return get_driver().session(default_access_mode=READ_ACCESS)
