"""Generic CRUD for custom graph objects.

Capabilities:
- create / read / list / update / delete objects defined in ``object_schema``
- link / unlink objects to existing nodes (incl. DDR ``Well`` / ``DailyReport``)
- provenance stamping (source/dataset/created/updated)
- guarded edits of DDR-derived nodes (admin override + non-destructive audit)
- automatic embedding of the registry ``embed_field`` so objects are searchable

All writes go through transactions and append to a ``(:ChangeLog)`` audit trail.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from graph_rag.config import get_settings
from graph_rag.embeddings import get_embedding_model
from graph_rag.neo4j_client import get_driver
from graph_rag.object_models import (
    LinkInput,
    ObjectCreate,
    ObjectValidationError,
    validate_create,
    validate_properties,
)
from graph_rag.object_schema import (
    SYSTEM_PROPERTY_KEYS,
    ObjectType,
    get_object_type,
    is_protected,
    object_constraints_cypher,
    object_vector_indexes_cypher,
    valid_target_labels,
)
from graph_rag.wellcodes import normalize_wellcode

logger = logging.getLogger(__name__)


class ObjectPermissionError(PermissionError):
    """Raised when a guarded operation is attempted without authorization."""


class ObjectNotFoundError(LookupError):
    """Raised when a target node cannot be matched."""


# --------------------------------------------------------------------------- #
# Schema migration
# --------------------------------------------------------------------------- #
_SCHEMA_READY = False


def ensure_object_schema(force: bool = False) -> None:
    """Create constraints + vector indexes for all registered object types (once)."""
    global _SCHEMA_READY
    if _SCHEMA_READY and not force:
        return
    settings = get_settings()
    driver = get_driver()
    with driver.session() as session:
        for stmt in object_constraints_cypher():
            session.run(stmt)
        for stmt in object_vector_indexes_cypher(settings.embedding_dimensions):
            session.run(stmt)
    _SCHEMA_READY = True
    logger.info("Object schema (constraints + vector indexes) ready")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _dataset_tag(override: Optional[str] = None) -> str:
    if override:
        return override.strip()
    from graph_rag.request_context import get_request_dataset

    ctx = get_request_dataset()
    if ctx:
        return ctx
    settings = get_settings()
    return (settings.manual_dataset or settings.graph_dataset or "").strip()


def _embed(text: Optional[str]) -> Optional[List[float]]:
    text = (text or "").strip()
    if not text:
        return None
    return get_embedding_model().encode(text).tolist()


def _split_props(obj_type: Optional[ObjectType], cleaned: Dict[str, Any]):
    """Separate plain props from temporal props that need date()/datetime()."""
    temporal = obj_type.temporal_props() if obj_type else {}
    plain = {k: v for k, v in cleaned.items() if k not in temporal}
    temporal_vals = {k: v for k, v in cleaned.items() if k in temporal}
    return plain, temporal_vals, temporal


def _temporal_set_clause(alias: str, temporal_vals: Dict[str, Any], temporal_types: Dict[str, str]) -> str:
    parts = []
    for k in temporal_vals:
        fn = "datetime" if temporal_types.get(k) == "datetime" else "date"
        parts.append(f"{alias}.`{k}` = {fn}($t_{k})")
    return (", " + ", ".join(parts)) if parts else ""


def _temporal_params(temporal_vals: Dict[str, Any]) -> Dict[str, Any]:
    return {f"t_{k}": v for k, v in temporal_vals.items()}


def _match_where(alias: str, key: Dict[str, Any]) -> tuple[str, Dict[str, Any]]:
    if not key:
        raise ObjectValidationError("A non-empty key is required to match a node")
    parts, params = [], {}
    for i, (k, v) in enumerate(key.items()):
        if k.lower() == "wellcode":
            v = normalize_wellcode(v, required=True)
        pname = f"k_{i}"
        # DailyReport.date (and any 'date' key) is a Neo4j Date — coerce the
        # string param with date() so equality matches instead of always failing.
        if k == "date" and isinstance(v, str):
            parts.append(f"{alias}.`{k}` = date(${pname})")
        else:
            parts.append(f"{alias}.`{k}` = ${pname}")
        params[pname] = v
    return " AND ".join(parts), params


def _serialize_node(props: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k, v in props.items():
        if k == "embedding":
            continue
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


def _audit(session, *, op: str, label: str, target: Dict[str, Any], actor: str,
           before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]]) -> None:
    session.run(
        """
        CREATE (c:ChangeLog {
            ts: datetime(), op: $op, label: $label, target: $target,
            actor: $actor, before: $before, after: $after
        })
        """,
        op=op,
        label=label,
        target=json.dumps(target, default=str),
        actor=actor or "unknown",
        before=json.dumps(before, default=str) if before is not None else None,
        after=json.dumps(after, default=str) if after is not None else None,
    )


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def create_object(payload: ObjectCreate, actor: str = "admin",
                  dataset_override: Optional[str] = None) -> Dict[str, Any]:
    if payload.label == "Formation" and not payload.properties.get("recordId"):
        from graph_rag.object_csv import _formation_record_id

        props = dict(payload.properties)
        wellcode = ""
        for link in payload.links:
            if link.target_label == "Well":
                wellcode = normalize_wellcode(link.target_key.get("wellcode")) or ""
                break
            if link.target_label == "DailyReport":
                wellcode = normalize_wellcode(link.target_key.get("wellcode")) or ""
                break
        props["recordId"] = _formation_record_id(
            wellcode,
            str(props.get("date", "")),
            str(props.get("serial", "")),
        )
        payload = ObjectCreate(label=payload.label, properties=props, links=payload.links)

    obj_type, cleaned, links = validate_create(payload)
    ensure_object_schema()
    dataset = _dataset_tag(dataset_override)

    plain, temporal_vals, temporal_types = _split_props(obj_type, cleaned)
    embedding = _embed(cleaned.get(obj_type.embed_field)) if obj_type.embed_field else None

    id_key = obj_type.id_key
    id_value = cleaned[id_key]
    temporal_clause = _temporal_set_clause("n", temporal_vals, temporal_types)

    cypher = f"""
    MERGE (n:`{obj_type.label}` {{`{id_key}`: $id_value}})
    ON CREATE SET n.createdAt = datetime(), n.createdBy = $actor
    SET n += $plain{temporal_clause},
        n.source = $source, n.dataset = $dataset,
        n.updatedAt = datetime(), n.updatedBy = $actor
    {"SET n.embedding = $embedding, n.embeddedAt = datetime()" if embedding is not None else ""}
    RETURN properties(n) AS props
    """

    params = {
        "id_value": id_value, "plain": plain, "actor": actor,
        "source": "manual", "dataset": dataset,
    }
    params.update(_temporal_params(temporal_vals))
    if embedding is not None:
        params["embedding"] = embedding

    driver = get_driver()
    # Atomic: node creation + all links + audit commit together. If any link
    # target does not exist, the whole transaction rolls back so no orphan
    # (unlinked) node is left behind — enforcing "every object must be linked".
    with driver.session() as session:
        tx = session.begin_transaction()
        try:
            record = tx.run(cypher, **params).single()
            result = _serialize_node(record["props"]) if record else {}
            for link in links:
                _link_in_session(tx, obj_type, id_value, link, actor)
            _audit(tx, op="create", label=obj_type.label,
                   target={id_key: id_value}, actor=actor, before=None, after=result)
            tx.commit()
        except Exception:
            tx.rollback()
            raise

    logger.info("Created %s %s=%s (dataset=%s, links=%d)",
                obj_type.label, id_key, id_value, dataset, len(links))
    return result


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def get_object(label: str, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    where, params = _match_where("n", key)
    with get_driver().session() as session:
        record = session.run(
            f"MATCH (n:`{label}`) WHERE {where} RETURN properties(n) AS props LIMIT 1",
            **params,
        ).single()
    return _serialize_node(record["props"]) if record else None


def list_objects(label: str, limit: int = 100, skip: int = 0,
                 search: Optional[str] = None) -> List[Dict[str, Any]]:
    obj_type = get_object_type(label)
    params: Dict[str, Any] = {"limit": min(max(limit, 1), 1000), "skip": max(skip, 0)}
    where = ""
    if search and obj_type:
        text_props = [p.name for p in obj_type.properties if p.type == "str"]
        if text_props:
            clauses = [f"toLower(toString(n.`{p}`)) CONTAINS $search" for p in text_props]
            where = "WHERE " + " OR ".join(clauses)
            params["search"] = search.lower()
    with get_driver().session() as session:
        rows = session.run(
            f"""
            MATCH (n:`{label}`) {where}
            RETURN properties(n) AS props
            ORDER BY coalesce(n.updatedAt, n.createdAt) DESC
            SKIP $skip LIMIT $limit
            """,
            **params,
        )
        return [_serialize_node(r["props"]) for r in rows]


# --------------------------------------------------------------------------- #
# Update (managed freely; DDR guarded)
# --------------------------------------------------------------------------- #
def update_object(label: str, key: Dict[str, Any], properties: Dict[str, Any],
                  actor: str = "admin", allow_ddr_edit: bool = False) -> Dict[str, Any]:
    ensure_object_schema()
    protected = is_protected(label)
    obj_type = get_object_type(label)

    if not protected and obj_type is None:
        raise ObjectValidationError(f"Unknown object type {label!r}")

    if protected:
        settings = get_settings()
        if not (allow_ddr_edit and settings.allow_ddr_edit):
            raise ObjectPermissionError(
                f"{label} is DDR-derived. Editing requires ALLOW_DDR_EDIT=true and an explicit "
                "allowDdrEdit override; the original values are preserved in the audit log."
            )
        cleaned = {k: v for k, v in properties.items() if k not in SYSTEM_PROPERTY_KEYS}
        temporal_clause, temporal_vals, temporal_types = "", {}, {}
        plain = cleaned
        embedding = None
        extra_flag = ", n.manualEdit = true"
    else:
        cleaned = validate_properties(obj_type, properties, enforce_required=False)
        plain, temporal_vals, temporal_types = _split_props(obj_type, cleaned)
        temporal_clause = _temporal_set_clause("n", temporal_vals, temporal_types)
        embedding = _embed(cleaned.get(obj_type.embed_field)) if (
            obj_type.embed_field and obj_type.embed_field in cleaned
        ) else None
        extra_flag = ""

    where, where_params = _match_where("n", key)

    with get_driver().session() as session:
        before_rec = session.run(
            f"MATCH (n:`{label}`) WHERE {where} RETURN properties(n) AS props LIMIT 1",
            **where_params,
        ).single()
        if not before_rec:
            raise ObjectNotFoundError(f"No {label} matched {key}")
        before = _serialize_node(before_rec["props"])

        cypher = f"""
        MATCH (n:`{label}`) WHERE {where}
        SET n += $plain{temporal_clause},
            n.updatedAt = datetime(), n.updatedBy = $actor{extra_flag}
        {"SET n.embedding = $embedding, n.embeddedAt = datetime()" if embedding is not None else ""}
        RETURN properties(n) AS props
        """
        params = {"plain": plain, "actor": actor, **where_params}
        params.update(_temporal_params(temporal_vals))
        if embedding is not None:
            params["embedding"] = embedding
        record = session.run(cypher, **params).single()
        after = _serialize_node(record["props"]) if record else {}

        _audit(session, op="update", label=label, target=key, actor=actor,
               before=before, after=after)

    logger.info("Updated %s %s by %s (ddr=%s)", label, key, actor, protected)
    return after


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def delete_object(label: str, key: Dict[str, Any], actor: str = "admin",
                  allow_ddr_edit: bool = False) -> bool:
    protected = is_protected(label)
    if protected:
        settings = get_settings()
        if not (allow_ddr_edit and settings.allow_ddr_edit):
            raise ObjectPermissionError(
                f"{label} is DDR-derived; deletion requires ALLOW_DDR_EDIT=true and allowDdrEdit."
            )
    where, where_params = _match_where("n", key)
    with get_driver().session() as session:
        before_rec = session.run(
            f"MATCH (n:`{label}`) WHERE {where} RETURN properties(n) AS props LIMIT 1",
            **where_params,
        ).single()
        if not before_rec:
            raise ObjectNotFoundError(f"No {label} matched {key}")
        before = _serialize_node(before_rec["props"])

        session.run(f"MATCH (n:`{label}`) WHERE {where} DETACH DELETE n", **where_params)
        _audit(session, op="delete", label=label, target=key, actor=actor,
               before=before, after=None)
    logger.info("Deleted %s %s by %s", label, key, actor)
    return True


# --------------------------------------------------------------------------- #
# Linking
# --------------------------------------------------------------------------- #
def _rel_pattern(obj_type: ObjectType, link: LinkInput) -> tuple[str, str]:
    """Return (left_arrow, right_arrow) for the relationship direction."""
    rule = next(
        (r for r in obj_type.relationships
         if r.type == link.rel_type and r.target_label == link.target_label),
        None,
    )
    if rule is None:
        raise ObjectValidationError(
            f"{obj_type.label}: relationship {link.rel_type}->{link.target_label} is not allowed"
        )
    # direction "out": (obj)-[r]->(target); "in": (obj)<-[r]-(target)
    if rule.direction == "out":
        return "-", "->"
    return "<-", "-"


def _link_in_session(session, obj_type: ObjectType, id_value: Any, link: LinkInput, actor: str) -> None:
    left, right = _rel_pattern(obj_type, link)
    tgt_where, tgt_params = _match_where("t", link.target_key)
    id_key = obj_type.id_key
    cypher = f"""
    MATCH (n:`{obj_type.label}` {{`{id_key}`: $id_value}})
    MATCH (t:`{link.target_label}`) WHERE {tgt_where}
    MERGE (n){left}[r:`{link.rel_type}`]{right}(t)
    RETURN count(r) AS linked
    """
    rec = session.run(cypher, id_value=id_value, **tgt_params).single()
    if not rec or not rec["linked"]:
        raise ObjectNotFoundError(
            f"Link failed: target {link.target_label} {link.target_key} not found"
        )


def link_objects(label: str, key: Dict[str, Any], link: LinkInput, actor: str = "admin") -> bool:
    obj_type = get_object_type(label)
    if obj_type is None:
        raise ObjectValidationError(f"Unknown object type {label!r}")
    if link.target_label not in valid_target_labels():
        raise ObjectValidationError(f"Cannot link to unknown label {link.target_label!r}")
    id_value = key.get(obj_type.id_key)
    if id_value is None:
        raise ObjectValidationError(f"key must contain {obj_type.id_key!r}")
    with get_driver().session() as session:
        _link_in_session(session, obj_type, id_value, link, actor)
        _audit(session, op="link", label=label, target={**key, "_link": link.model_dump()},
               actor=actor, before=None, after=None)
    return True


def unlink_objects(label: str, key: Dict[str, Any], link: LinkInput, actor: str = "admin") -> bool:
    obj_type = get_object_type(label)
    if obj_type is None:
        raise ObjectValidationError(f"Unknown object type {label!r}")
    left, right = _rel_pattern(obj_type, link)
    id_key = obj_type.id_key
    id_value = key.get(id_key)
    tgt_where, tgt_params = _match_where("t", link.target_key)
    with get_driver().session() as session:
        session.run(
            f"""
            MATCH (n:`{label}` {{`{id_key}`: $id_value}}){left}[r:`{link.rel_type}`]{right}(t:`{link.target_label}`)
            WHERE {tgt_where}
            DELETE r
            """,
            id_value=id_value, **tgt_params,
        )
        _audit(session, op="unlink", label=label, target={**key, "_link": link.model_dump()},
               actor=actor, before=None, after=None)
    return True


CSV_IMPORT_BATCH = 1000


def import_objects_csv(
    label: str,
    filename: str,
    content: bytes,
    actor: str = "admin",
    dataset_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse CSV/Excel and create graph objects.

    Formation (and other non-embedded types) use a fast batched UNWIND path.
    Embeddable types (Lesson/Event/Document) fall back to per-row create so each
    row's text can be embedded.
    """
    from graph_rag.object_csv import parse_objects_csv

    payloads = parse_objects_csv(label, filename, content)
    obj_type = get_object_type(label)
    id_key = obj_type.id_key if obj_type else "id"

    if label == "Formation":
        return _bulk_import_formation(payloads, actor, dataset_override)

    if obj_type is not None and not obj_type.embed_field:
        # Generic non-embedded types could also be batched later; per-row for now.
        pass

    created = 0
    errors: List[Dict[str, Any]] = []
    ids: List[str] = []
    for row_num, payload in enumerate(payloads, start=2):
        try:
            result = create_object(payload, actor=actor, dataset_override=dataset_override)
            created += 1
            if result.get(id_key) is not None:
                ids.append(str(result[id_key]))
        except Exception as exc:  # noqa: BLE001 — collect per-row errors, keep going
            errors.append({"row": row_num, "id": payload.properties.get(id_key), "error": str(exc)})

    logger.info("CSV import %s: %d/%d created (%d errors)", label, created, len(payloads), len(errors))
    return {
        "status": "success" if not errors else "partial",
        "label": label,
        "totalRows": len(payloads),
        "created": created,
        "failed": len(errors),
        "ids": ids[:50],
        "errors": errors[:20],
    }


def _bulk_import_formation(
    payloads: List[ObjectCreate],
    actor: str = "admin",
    dataset_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Batched UNWIND import for Formation rows (no embeddings).

    A Formation node is only created when its Well exists (enforces the
    'every object must be linked' rule); the DailyReport link is added when a
    matching report exists. Missing wells are reported, not created as orphans.
    """
    ensure_object_schema()
    obj_type = get_object_type("Formation")
    dataset = _dataset_tag(dataset_override)

    rows: List[Dict[str, Any]] = []
    for payload in payloads:
        cleaned = validate_properties(obj_type, payload.properties, enforce_required=False)
        wellcode = ""
        date_val = cleaned.get("date")
        for link in payload.links:
            if link.target_label in ("Well", "DailyReport"):
                wellcode = normalize_wellcode(link.target_key.get("wellcode")) or ""
                date_val = date_val or link.target_key.get("date")
                if link.target_label == "Well":
                    break
        if not wellcode or not cleaned.get("recordId"):
            continue
        props = {k: v for k, v in cleaned.items() if k != "date"}
        rows.append({"recordId": cleaned["recordId"], "wellcode": wellcode,
                     "date": date_val, "props": props})

    total = len(rows)
    cypher = """
    UNWIND $rows AS row
    MATCH (w:Well {wellcode: row.wellcode})
    MERGE (n:Formation {recordId: row.recordId})
    ON CREATE SET n.createdAt = datetime(), n.createdBy = $actor
    SET n += row.props,
        n.source = 'manual', n.dataset = $dataset,
        n.updatedAt = datetime(), n.updatedBy = $actor,
        n.date = CASE WHEN row.date IS NULL OR row.date = '' THEN n.date ELSE date(row.date) END
    MERGE (n)-[:PENETRATED_IN]->(w)
    WITH n, row
    OPTIONAL MATCH (dr:DailyReport {wellcode: row.wellcode})
    WHERE row.date IS NOT NULL AND row.date <> '' AND dr.date = date(row.date)
    FOREACH (_ IN CASE WHEN dr IS NULL THEN [] ELSE [1] END |
        MERGE (dr)-[:IN_FORMATION]->(n))
    RETURN count(DISTINCT n) AS created
    """

    created = 0
    driver = get_driver()
    with driver.session() as session:
        for start in range(0, total, CSV_IMPORT_BATCH):
            batch = rows[start:start + CSV_IMPORT_BATCH]
            rec = session.run(cypher, rows=batch, actor=actor, dataset=dataset).single()
            created += int(rec["created"]) if rec and rec["created"] is not None else 0
        session.run(
            """
            CREATE (c:ChangeLog {ts: datetime(), op: 'import', label: 'Formation',
                target: $target, actor: $actor, before: null, after: $after})
            """,
            target=f"{total} rows",
            actor=actor,
            after=f"created={created}",
        )

    failed = total - created
    logger.info("Formation bulk import: %d/%d created (%d skipped: well not found)",
                created, total, failed)
    return {
        "status": "success" if failed == 0 else "partial",
        "label": "Formation",
        "totalRows": total,
        "created": created,
        "failed": failed,
        "ids": [],
        "errors": (
            [{"error": f"{failed} row(s) skipped — WellCode not found in graph (no orphan created)"}]
            if failed else []
        ),
    }
