"""Registry of custom graph object types (the source of truth for add/edit).

Add a new object type to the private graph by adding an entry to ``OBJECT_TYPES`` —
no new endpoint or service code is required. Each entry declares:

- the node label and its unique ``id_key``
- typed, optionally-required property specs
- an optional ``embed_field`` (its text is embedded so the object is searchable)
- the relationship rules that may connect it to other nodes

DDR-derived labels (``PROTECTED_LABELS``) are NOT in this registry. They can only
be edited through the guarded edit path (admin override + audit), never created
or freely overwritten here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# DDR-derived / system labels built by the ETL pipeline. Guarded against edits.
PROTECTED_LABELS: frozenset[str] = frozenset(
    {"Well", "DailyReport", "MudProperties", "BitRecord", "BitType", "OperationBlock", "EventCandidate"}
)

# Property names the service manages automatically — never user-settable.
SYSTEM_PROPERTY_KEYS: frozenset[str] = frozenset(
    {
        "embedding",
        "embeddedAt",
        "source",
        "dataset",
        "createdAt",
        "createdBy",
        "updatedAt",
        "updatedBy",
    }
)

SOURCE_MANUAL = "manual"

VALID_PROP_TYPES = {"str", "int", "float", "bool", "date", "datetime"}
VALID_DIRECTIONS = {"out", "in"}


@dataclass(frozen=True)
class PropertySpec:
    name: str
    type: str = "str"
    required: bool = False
    description: str = ""


@dataclass(frozen=True)
class RelationshipRule:
    type: str          # relationship type, e.g. "LEARNED_FROM"
    direction: str     # "out" = (object)-[r]->(target); "in" = (target)-[r]->(object)
    target_label: str  # label of the other endpoint, e.g. "DailyReport"
    description: str = ""


@dataclass(frozen=True)
class ObjectType:
    label: str
    id_key: str
    properties: Tuple[PropertySpec, ...]
    embed_field: Optional[str] = None
    relationships: Tuple[RelationshipRule, ...] = ()
    description: str = ""

    def property(self, name: str) -> Optional[PropertySpec]:
        return next((p for p in self.properties if p.name == name), None)

    def temporal_props(self) -> Dict[str, str]:
        return {p.name: p.type for p in self.properties if p.type in ("date", "datetime")}


# --------------------------------------------------------------------------- #
# Registry — add new object types here.
# --------------------------------------------------------------------------- #
_REGISTRY: Dict[str, ObjectType] = {}


def _validate_object_type(obj: ObjectType) -> None:
    if obj.label in PROTECTED_LABELS:
        raise ValueError(f"{obj.label} is a protected DDR label and cannot be registered")
    if obj.property(obj.id_key) is None:
        raise ValueError(f"{obj.label}: id_key {obj.id_key!r} is not a declared property")
    for p in obj.properties:
        if p.type not in VALID_PROP_TYPES:
            raise ValueError(f"{obj.label}.{p.name}: invalid type {p.type!r}")
    if obj.embed_field and obj.property(obj.embed_field) is None:
        raise ValueError(f"{obj.label}: embed_field {obj.embed_field!r} is not a declared property")
    for r in obj.relationships:
        if r.direction not in VALID_DIRECTIONS:
            raise ValueError(f"{obj.label}: relationship {r.type} has invalid direction {r.direction!r}")


def _seed(obj: ObjectType) -> ObjectType:
    _validate_object_type(obj)
    _REGISTRY[obj.label] = obj
    return obj


# Formation — DDR export shape (WellCode, fDate, Serial, DepthPoint, FormationCode, …)
_seed(ObjectType(
    label="Formation",
    id_key="recordId",
    description="A formation pick from the DDR (one row per well / date / depth).",
    properties=(
        PropertySpec("recordId", "str", required=True,
                     description="Unique row key: {WellCode}|{fDate}|{Serial}| (auto on import)"),
        PropertySpec("formationCode", "str", required=True, description="DDR FormationCode"),
        PropertySpec("formationName", "str", required=True, description="DDR FormationName"),
        PropertySpec("depthPoint", "float", description="DDR DepthPoint"),
        PropertySpec("serial", "str", description="DDR Serial"),
        PropertySpec("lithology", "str", description="DDR LithologyName"),
        PropertySpec("date", "date", description="DDR fDate"),
    ),
    relationships=(
        RelationshipRule("IN_FORMATION", "in", "DailyReport",
                         "(DailyReport)-[:IN_FORMATION]->(Formation)"),
        RelationshipRule("PENETRATED_IN", "out", "Well",
                         "(Formation)-[:PENETRATED_IN]->(Well)"),
    ),
))

# Lesson — the KNOWLEDGE_NODE contribution (embedded, searchable).
_seed(ObjectType(
    label="Lesson",
    id_key="id",
    description="A lesson learned / best practice captured from operations.",
    properties=(
        PropertySpec("id", "str", required=True),
        PropertySpec("title", "str", required=True),
        PropertySpec("text", "str", required=True, description="Lesson body (embedded)"),
        PropertySpec("category", "str"),
        PropertySpec("severity", "str", description="info | low | medium | high | critical"),
    ),
    embed_field="text",
    relationships=(
        RelationshipRule("LEARNED_FROM", "out", "DailyReport",
                         "(Lesson)-[:LEARNED_FROM]->(DailyReport)"),
        RelationshipRule("ABOUT_WELL", "out", "Well", "(Lesson)-[:ABOUT_WELL]->(Well)"),
        RelationshipRule("ADDRESSES", "out", "Event", "(Lesson)-[:ADDRESSES]->(Event)"),
    ),
))

# Event / Problem — drilling events and NPT (embedded, searchable).
_seed(ObjectType(
    label="Event",
    id_key="id",
    description="A drilling event or problem (e.g. stuck pipe, losses, NPT).",
    properties=(
        PropertySpec("id", "str", required=True),
        PropertySpec("type", "str", required=True, description="Event/problem type"),
        PropertySpec("text", "str", required=True, description="Description (embedded)"),
        PropertySpec("depth", "float"),
        PropertySpec("date", "date"),
        PropertySpec("severity", "str"),
    ),
    embed_field="text",
    relationships=(
        RelationshipRule("OCCURRED_IN", "out", "DailyReport",
                         "(Event)-[:OCCURRED_IN]->(DailyReport)"),
        RelationshipRule("ON_WELL", "out", "Well", "(Event)-[:ON_WELL]->(Well)"),
    ),
))

# Document / reference (embedded, searchable).
_seed(ObjectType(
    label="Document",
    id_key="id",
    description="A reference document linked into the graph.",
    properties=(
        PropertySpec("id", "str", required=True),
        PropertySpec("title", "str", required=True),
        PropertySpec("url", "str"),
        PropertySpec("text", "str", description="Extracted text / abstract (embedded)"),
        PropertySpec("docType", "str"),
    ),
    embed_field="text",
    relationships=(
        RelationshipRule("DESCRIBES", "out", "Well", "(Document)-[:DESCRIBES]->(Well)"),
        RelationshipRule("REFERS_TO", "out", "DailyReport", "(Document)-[:REFERS_TO]->(DailyReport)"),
    ),
))


# --------------------------------------------------------------------------- #
# Accessors
# --------------------------------------------------------------------------- #
def get_object_type(label: str) -> Optional[ObjectType]:
    return _REGISTRY.get(label)


def all_object_types() -> List[ObjectType]:
    return list(_REGISTRY.values())


def managed_labels() -> List[str]:
    return list(_REGISTRY.keys())


def is_protected(label: str) -> bool:
    return label in PROTECTED_LABELS


def valid_target_labels() -> frozenset[str]:
    """Labels a relationship may point at: managed objects + DDR nodes."""
    return frozenset(_REGISTRY.keys()) | PROTECTED_LABELS


def vector_index_name(label: str) -> str:
    return f"{label.lower()}Embeddings"


def registry_as_dict() -> Dict[str, dict]:
    """Serializable registry for the /schema/objects endpoint and the editor UI."""
    out: Dict[str, dict] = {}
    for label, obj in _REGISTRY.items():
        out[label] = {
            "label": obj.label,
            "idKey": obj.id_key,
            "description": obj.description,
            "embedField": obj.embed_field,
            "properties": [
                {"name": p.name, "type": p.type, "required": p.required, "description": p.description}
                for p in obj.properties
            ],
            "relationships": [
                {"type": r.type, "direction": r.direction, "targetLabel": r.target_label,
                 "description": r.description}
                for r in obj.relationships
            ],
        }
    return out


def object_constraints_cypher() -> List[str]:
    """Uniqueness constraints for every managed label's id_key."""
    stmts: List[str] = []
    for label, obj in _REGISTRY.items():
        cname = f"obj_{label.lower()}_{obj.id_key.lower()}"
        stmts.append(
            f"CREATE CONSTRAINT {cname} IF NOT EXISTS "
            f"FOR (n:`{label}`) REQUIRE n.`{obj.id_key}` IS UNIQUE"
        )
    return stmts


def object_vector_indexes_cypher(dimensions: int = 384) -> List[str]:
    """Vector indexes for every managed label that has an embed_field."""
    stmts: List[str] = []
    for label, obj in _REGISTRY.items():
        if not obj.embed_field:
            continue
        idx = vector_index_name(label)
        stmts.append(
            f"CREATE VECTOR INDEX {idx} IF NOT EXISTS "
            f"FOR (n:`{label}`) ON n.embedding "
            f"OPTIONS {{ indexConfig: {{ "
            f"`vector.dimensions`: {int(dimensions)}, "
            f"`vector.similarity_function`: 'cosine' }} }}"
        )
    return stmts


def knowledge_vector_indexes() -> List[str]:
    """Names of vector indexes for embeddable managed labels (for retrieval)."""
    return [vector_index_name(obj.label) for obj in _REGISTRY.values() if obj.embed_field]
