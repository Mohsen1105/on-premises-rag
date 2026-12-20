// Safe handling for both known console-noise Well nodes.
// Prefer scripts/cleanup_bogus_wellcode.py because it writes the required
// timestamped external backup/rollback artifact before any mutation.
// :param bogusWellcodes => ['(6306 rows affected)', 'COMPLETION TIME: 2025-11-07T11:37:47.8770515+03:30'];

// Dry run: inspect every property and relationship using current element IDs.
MATCH (w:Well)
WHERE any(value IN $bogusWellcodes WHERE toLower(w.wellcode) = toLower(value))
OPTIONAL MATCH (w)-[r]-(other)
RETURN elementId(w) AS element_id,
       labels(w) AS labels,
       properties(w) AS properties,
       collect({
         rel_element_id: elementId(r),
         rel_type: type(r),
         direction: CASE WHEN r IS NULL THEN null
                         WHEN elementId(startNode(r)) = elementId(w) THEN 'out' ELSE 'in' END,
         other_element_id: elementId(other),
         other_labels: labels(other),
         other_key: coalesce(other.wellcode, other.id, other.recordId, elementId(other)),
         rel_properties: properties(r)
       }) AS relationships;

// Phase 0 action after the external backup is reviewed: non-destructive exclusion.
MATCH (w:Well)
WHERE any(value IN $bogusWellcodes WHERE toLower(w.wellcode) = toLower(value))
SET w.excluded_from_crosswalk = true,
    w.exclusion_reason = 'sql_console_noise_wellcode',
    w.excluded_at = datetime()
RETURN count(w) AS excluded_well_nodes;

// No deletion query is provided here. Deletion requires explicit product-owner
// approval and the script's --owner-approved-delete guard.
