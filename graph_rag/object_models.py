"""Validation + type coercion for custom objects, driven by the registry."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from graph_rag.object_schema import (
    SYSTEM_PROPERTY_KEYS,
    ObjectType,
    get_object_type,
    is_protected,
    valid_target_labels,
)


class ObjectValidationError(ValueError):
    """Raised when a submitted object fails registry validation."""


class LinkInput(BaseModel):
    rel_type: str = Field(..., alias="relType")
    target_label: str = Field(..., alias="targetLabel")
    target_key: Dict[str, Any] = Field(..., alias="targetKey")

    model_config = {"populate_by_name": True}


class ObjectCreate(BaseModel):
    label: str
    properties: Dict[str, Any] = Field(default_factory=dict)
    links: List[LinkInput] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class ObjectUpdate(BaseModel):
    key: Dict[str, Any] = Field(..., description="Match properties identifying the node")
    properties: Dict[str, Any] = Field(default_factory=dict)
    allow_ddr_edit: bool = Field(False, alias="allowDdrEdit")

    model_config = {"populate_by_name": True}


def _coerce(value: Any, ptype: str, field_name: str) -> Any:
    if value is None or value == "":
        return None
    try:
        if ptype == "str":
            return str(value)
        if ptype == "int":
            return int(value)
        if ptype == "float":
            return float(value)
        if ptype == "bool":
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("1", "true", "yes", "on")
        if ptype in ("date", "datetime"):
            # stored via Cypher date()/datetime(); keep ISO string here
            text = str(value).strip()
            if ptype == "date":
                text = text[:10]
                if len(text) != 10 or text[4] != "-" or text[7] != "-":
                    raise ValueError("date must be YYYY-MM-DD")
            return text
    except (TypeError, ValueError) as exc:
        raise ObjectValidationError(f"{field_name}: cannot convert {value!r} to {ptype} ({exc})")
    return value


def validate_properties(
    obj_type: ObjectType,
    properties: Dict[str, Any],
    enforce_required: bool = True,
) -> Dict[str, Any]:
    """Return cleaned, type-coerced props; reject unknown/system/missing keys.

    Set ``enforce_required=False`` for partial updates.
    """
    cleaned: Dict[str, Any] = {}
    declared = {p.name: p for p in obj_type.properties}

    for key, value in properties.items():
        if key in SYSTEM_PROPERTY_KEYS:
            raise ObjectValidationError(f"{key!r} is a managed system property and cannot be set")
        spec = declared.get(key)
        if spec is None:
            raise ObjectValidationError(
                f"{obj_type.label}: unknown property {key!r}. "
                f"Allowed: {sorted(declared)}"
            )
        coerced = _coerce(value, spec.type, f"{obj_type.label}.{key}")
        if coerced is not None:
            cleaned[key] = coerced

    if enforce_required:
        for spec in obj_type.properties:
            if spec.required and not cleaned.get(spec.name):
                raise ObjectValidationError(f"{obj_type.label}.{spec.name} is required")

    return cleaned


def validate_create(
    payload: ObjectCreate,
    require_link: Optional[bool] = None,
) -> tuple[ObjectType, Dict[str, Any], List[LinkInput]]:
    obj_type = get_object_type(payload.label)
    if obj_type is None:
        if is_protected(payload.label):
            raise ObjectValidationError(
                f"{payload.label} is a DDR-derived label; it cannot be created, only edited (guarded)."
            )
        raise ObjectValidationError(f"Unknown object type {payload.label!r}")

    cleaned = validate_properties(obj_type, payload.properties)
    if not cleaned.get(obj_type.id_key):
        raise ObjectValidationError(f"{obj_type.label}.{obj_type.id_key} (id) is required")

    targets = valid_target_labels()
    for link in payload.links:
        if link.target_label not in targets:
            raise ObjectValidationError(f"Cannot link to unknown label {link.target_label!r}")
        allowed = {(r.type, r.target_label) for r in obj_type.relationships}
        if (link.rel_type, link.target_label) not in allowed:
            raise ObjectValidationError(
                f"{obj_type.label}: relationship {link.rel_type}->{link.target_label} not allowed. "
                f"Allowed: {sorted(allowed)}"
            )

    if require_link is None:
        try:
            from graph_rag.config import get_settings

            require_link = get_settings().require_object_link
        except Exception:  # noqa: BLE001 - default to enforcing the rule
            require_link = True

    if require_link and not payload.links:
        allowed_rels = sorted({f"{r.type}->{r.target_label}" for r in obj_type.relationships})
        if not allowed_rels:
            raise ObjectValidationError(
                f"{obj_type.label} declares no relationships, so it cannot satisfy the "
                "'every object must be linked' rule. Add a relationship rule to its registry entry."
            )
        raise ObjectValidationError(
            f"{obj_type.label} must be linked to at least one existing node. "
            f"Provide a link using one of: {allowed_rels}"
        )

    return obj_type, cleaned, payload.links
