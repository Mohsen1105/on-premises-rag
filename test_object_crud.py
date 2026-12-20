"""Tests for the custom object registry, validation, and CRUD.

Pure-Python registry/validation tests always run. The CRUD integration test is
skipped automatically when Neo4j is not reachable.
"""

from __future__ import annotations

import pytest

from graph_rag.object_models import (
    ObjectCreate,
    ObjectValidationError,
    validate_create,
    validate_properties,
)
from graph_rag.object_schema import (
    PROTECTED_LABELS,
    get_object_type,
    is_protected,
    managed_labels,
    object_constraints_cypher,
    object_vector_indexes_cypher,
    registry_as_dict,
)


# --------------------------- registry --------------------------------------- #
def test_seed_types_registered():
    for label in ("Formation", "Lesson", "Event", "Document"):
        assert get_object_type(label) is not None
    assert "Formation" in managed_labels()


def test_protected_labels_not_registered():
    for label in PROTECTED_LABELS:
        assert get_object_type(label) is None
        assert is_protected(label)


def test_registry_serialization():
    data = registry_as_dict()
    assert data["Lesson"]["idKey"] == "id"
    assert data["Lesson"]["embedField"] == "text"
    assert any(r["type"] == "LEARNED_FROM" for r in data["Lesson"]["relationships"])


def test_constraints_and_indexes_cypher():
    constraints = object_constraints_cypher()
    assert any("Formation" in c and "IS UNIQUE" in c for c in constraints)
    indexes = object_vector_indexes_cypher(384)
    # Formation has no embed_field -> no index; Lesson/Event/Document do
    assert any("lessonEmbeddings" in i for i in indexes)
    assert not any("formationEmbeddings" in i for i in indexes)


# --------------------------- validation ------------------------------------- #
def test_validate_required_field():
    lesson = get_object_type("Lesson")
    with pytest.raises(ObjectValidationError):
        validate_properties(lesson, {"id": "L1"})  # missing title/text


def test_validate_rejects_unknown_and_system_props():
    formation = get_object_type("Formation")
    with pytest.raises(ObjectValidationError):
        validate_properties(formation, {
            "recordId": "X", "formationCode": "C", "formationName": "N", "bogus": 1,
        })
    with pytest.raises(ObjectValidationError):
        validate_properties(formation, {
            "recordId": "X", "formationCode": "C", "formationName": "N", "embedding": [1, 2],
        })


def test_validate_type_coercion():
    formation = get_object_type("Formation")
    cleaned = validate_properties(formation, {
        "recordId": "GS-004|1929-07-28|1|",
        "formationCode": "FRM-001",
        "formationName": "Asmari",
        "depthPoint": "1234.5",
    })
    assert cleaned["depthPoint"] == 1234.5


def test_validate_create_rejects_protected_label():
    with pytest.raises(ObjectValidationError):
        validate_create(ObjectCreate(label="Well", properties={"wellcode": "X-1"}))


def test_validate_create_link_rules():
    payload = ObjectCreate(
        label="Lesson",
        properties={"id": "L1", "title": "t", "text": "body"},
        links=[{"relType": "LEARNED_FROM", "targetLabel": "DailyReport", "targetKey": {"wellcode": "GS-004"}}],
    )
    obj_type, cleaned, links = validate_create(payload)
    assert cleaned["id"] == "L1"
    assert links[0].rel_type == "LEARNED_FROM"

    bad = ObjectCreate(
        label="Lesson",
        properties={"id": "L2", "title": "t", "text": "body"},
        links=[{"relType": "NOPE", "targetLabel": "Well", "targetKey": {"wellcode": "GS-004"}}],
    )
    with pytest.raises(ObjectValidationError):
        validate_create(bad)


def test_create_requires_at_least_one_link():
    no_link = ObjectCreate(
        label="Formation",
        properties={
            "recordId": "X",
            "formationCode": "FRM-001",
            "formationName": "Asmari",
        },
    )
    # Rule enforced by default
    with pytest.raises(ObjectValidationError):
        validate_create(no_link, require_link=True)
    # Explicitly relaxed (config REQUIRE_OBJECT_LINK=false)
    relaxed = ObjectCreate(
        label="Formation",
        properties={
            "recordId": "X",
            "formationCode": "C",
            "formationName": "N",
        },
    )
    obj_type, cleaned, links = validate_create(relaxed, require_link=False)
    assert cleaned["formationCode"] == "C"
    assert links == []


# --------------------------- integration (needs Neo4j) ---------------------- #
def _neo4j_available() -> bool:
    try:
        from graph_rag.neo4j_client import get_driver
        with get_driver().session() as s:
            s.run("RETURN 1").consume()
        return True
    except Exception:
        return False


def _any_wellcode() -> str | None:
    from graph_rag.neo4j_client import get_driver
    with get_driver().session() as s:
        row = s.run("MATCH (w:Well) RETURN w.wellcode AS wc LIMIT 1").single()
    return row["wc"] if row else None


@pytest.mark.skipif(not _neo4j_available(), reason="Neo4j not reachable")
def test_crud_roundtrip():
    from graph_rag.object_service import (
        create_object,
        delete_object,
        get_object,
        update_object,
    )

    wellcode = _any_wellcode()
    if not wellcode:
        pytest.skip("No Well nodes to link to (every object must be linked)")

    payload = ObjectCreate(
        label="Formation",
        properties={
            "recordId": f"TEST|{wellcode}|2020-01-01|1|",
            "formationCode": "FRM-PYTEST",
            "formationName": "TEST_FORMATION_PYTEST",
            "depthPoint": 100.0,
            "lithology": "Sandstone",
        },
        links=[{"relType": "PENETRATED_IN", "targetLabel": "Well", "targetKey": {"wellcode": wellcode}}],
    )
    created = create_object(payload, actor="pytest")
    assert created["formationName"] == "TEST_FORMATION_PYTEST"

    fetched = get_object("Formation", {"recordId": f"TEST|{wellcode}|2020-01-01|1|"})
    assert fetched and fetched["depthPoint"] == 100.0

    updated = update_object(
        "Formation",
        {"recordId": f"TEST|{wellcode}|2020-01-01|1|"},
        {"lithology": "Limestone"},
        actor="pytest",
    )
    assert updated["lithology"] == "Limestone"

    rid = f"TEST|{wellcode}|2020-01-01|1|"
    assert delete_object("Formation", {"recordId": rid}, actor="pytest")
    assert get_object("Formation", {"recordId": rid}) is None


@pytest.mark.skipif(not _neo4j_available(), reason="Neo4j not reachable")
def test_create_with_missing_link_target_rolls_back():
    """A link to a non-existent node must abort creation (no orphan node)."""
    from graph_rag.object_service import ObjectNotFoundError, create_object, get_object

    payload = ObjectCreate(
        label="Formation",
        properties={
            "recordId": "TEST_ORPHAN|NO_SUCH|2020-01-01|1|",
            "formationCode": "X",
            "formationName": "TEST_ORPHAN_PYTEST",
        },
        links=[{"relType": "PENETRATED_IN", "targetLabel": "Well",
                "targetKey": {"wellcode": "NO_SUCH_WELL_ZZZ"}}],
    )
    with pytest.raises(ObjectNotFoundError):
        create_object(payload, actor="pytest")
    assert get_object("Formation", {"recordId": "TEST_ORPHAN|NO_SUCH|2020-01-01|1|"}) is None
