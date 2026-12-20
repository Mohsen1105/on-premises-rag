"""Refresh the managed Drilling3 projection without replacing the Neo4j store."""

from contextlib import closing
from itertools import islice

import pyodbc

from graph_rag.config import get_settings
from graph_rag.embeddings import get_embedding_model
from graph_rag.neo4j_client import get_driver
from graph_rag.wells import clear_well_code_cache
from pipeline.import_drilling3 import LOCAL_SQL, read_snapshot, write_records
from pipeline.drilling3_source import SOURCES

MANAGED_LINKS = [relation for _, _, relation, _ in SOURCES] + [
    "HAS_DAILY_REPORT", "ON_WELL", "NEXT_DAY", "IN_FORMATION",
    "PENETRATED_IN", "DERIVED_FROM", "HAS_EVENT_CANDIDATE", "EVIDENCED_BY",
]


def load_source():
    connection_string = get_settings().rdbms_conn_string or LOCAL_SQL
    with closing(pyodbc.connect(connection_string, timeout=5)) as connection:
        connection.timeout = 120
        with closing(connection.cursor()) as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        return read_snapshot(connection)


def prepare_nodes(tx, label, identity_label, key, rows):
    """Keep stable identities, and hide missing source rows without deleting data."""
    tx.run(f"""
        MATCH (n:{label} {{source_database: 'Drilling3'}})
        SET n:{identity_label}
    """).consume()
    tx.run(f"""
        MATCH (n:{identity_label}:{label})
        WHERE NOT n.{key} IN $keys
        REMOVE n:{label}
        SET n.retired_at = datetime()
        WITH n
        OPTIONAL MATCH (n)-[r]-(other {{source_database: 'Drilling3'}})
        WHERE type(r) IN $links
        DELETE r
    """, keys=[row[key] for row in rows], links=MANAGED_LINKS).consume()
    if label in ("Well", "DailyReport"):
        # Release old business keys before relabeling renamed wells and their days.
        tx.run(f"""
            UNWIND $rows AS row
            MATCH (n:{identity_label}:{label} {{{key}: row.{key}}})
            WHERE n.wellcode <> row.wellcode
            REMOVE n:{label}
        """, rows=[{key: row[key], "wellcode": row["wellcode"]} for row in rows]).consume()


def embed_reports(tx, days):
    existing = {
        row["key"]: row for row in tx.run("""
            MATCH (d:Drilling3Day)
            RETURN d.source_key AS key, d.summary AS summary,
                   d.embedding IS NOT NULL AND coalesce(d.needsEmbedding, false) = false AS ready
        """)
    }
    prepared = []
    pending = []
    for report in days:
        row = dict.fromkeys(("fromPoint", "toPoint", "morningDepth")) | report
        row["needsEmbedding"] = False
        previous = existing.get(row["source_key"], {})
        if not row["summary"]:
            row.update(embedding=None, embeddedAt=None)
        elif not previous.get("ready") or previous["summary"] != row["summary"]:
            pending.append(row)
        prepared.append(row)
    if pending:
        model = get_embedding_model()
        dimensions = get_settings().embedding_dimensions
        remaining = iter(pending)
        while batch := list(islice(remaining, 64)):
            vectors = model.encode([row["summary"] for row in batch], show_progress_bar=False)
            for row, vector in zip(batch, vectors, strict=True):
                if len(vector) != dimensions:
                    raise ValueError(f"Expected {dimensions} embedding dimensions, got {len(vector)}")
                row["embedding"] = vector.tolist()
    return prepared, len(pending)


def sync_projection(tx, snapshot):
    _, wells, days, groups, formations, events = snapshot
    prepare_nodes(tx, "Well", "Drilling3Well", "baseFormId", wells)
    prepare_nodes(tx, "DailyReport", "Drilling3Day", "source_key", days)
    prepare_nodes(tx, "Formation", "Drilling3Formation", "source_key", formations)
    prepare_nodes(tx, "EventCandidate", "Drilling3Event", "id", events)
    days, embedded = embed_reports(tx, days)

    tx.run("""
        UNWIND $rows AS row
        MERGE (w:Drilling3Well {baseFormId: row.baseFormId})
        SET w += row, w:Well, w.loaded_at = datetime(), w.retired_at = null
    """, rows=wells).consume()
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Drilling3Well:Well {baseFormId: row.baseFormId})
        MERGE (d:Drilling3Day {source_key: row.source_key})
        SET d += row, d:DailyReport, d.loaded_at = datetime(), d.retired_at = null
        FOREACH (_ IN CASE WHEN row.embedding IS NULL THEN [] ELSE [1] END |
            SET d.embeddedAt = datetime())
        WITH w, d
        OPTIONAL MATCH (old:Drilling3Well)-[link:HAS_DAILY_REPORT]->(d)
        WHERE old <> w
        DELETE link
        WITH DISTINCT w, d
        MERGE (w)-[:HAS_DAILY_REPORT]->(d)
    """, rows=days).consume()
    for label, (relation, rows) in groups.items():
        prepare_nodes(tx, label, "Drilling3Record", "id", rows)
        write_records(tx, label, relation, rows)
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Drilling3Well:Well {wellcode: row.wellcode})-[:HAS_DAILY_REPORT]->
              (d:Drilling3Day:DailyReport {date: row.date})
        MATCH (depth:Drilling3Record:DailyDepth {id: row.general_data_id})
        MERGE (f:Drilling3Formation {source_key: row.source_key})
        SET f += row, f:Formation, f.loaded_at = datetime(), f.retired_at = null
        WITH w, d, depth, f
        OPTIONAL MATCH (old:Drilling3Day)-[r:IN_FORMATION]->(f)
        WHERE old <> d
        DELETE r
        WITH DISTINCT w, d, depth, f
        OPTIONAL MATCH (f)-[r:PENETRATED_IN]->(old:Drilling3Well)
        WHERE old <> w
        DELETE r
        WITH DISTINCT w, d, depth, f
        MERGE (d)-[:IN_FORMATION]->(f)
        MERGE (f)-[:PENETRATED_IN]->(w)
        MERGE (f)-[:DERIVED_FROM]->(depth)
    """, rows=formations).consume()
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Drilling3Well:Well {wellcode: row.wellcode})-[:HAS_DAILY_REPORT]->
              (d:Drilling3Day:DailyReport {date: row.date})
        MATCH (o:Drilling3Record:OperationBlock {id: row.operation_block_id})
        MERGE (e:Drilling3Event {id: row.id})
        SET e += row, e:EventCandidate, e.loaded_at = datetime(), e.retired_at = null
        WITH w, d, o, e
        OPTIONAL MATCH (e)-[r:EVIDENCED_BY]->(old:Drilling3Record)
        WHERE old <> o
        DELETE r
        WITH DISTINCT w, d, o, e
        MERGE (d)-[:HAS_EVENT_CANDIDATE]->(e)
        MERGE (e)-[:EVIDENCED_BY]->(o)
        MERGE (e)-[:ON_WELL]->(w)
    """, rows=events).consume()
    tx.run("""
        MATCH (a:Drilling3Day)-[r:NEXT_DAY]->(b:Drilling3Day)
        WHERE NOT a:DailyReport OR NOT b:DailyReport OR a.wellcode <> b.wellcode
           OR a.date + duration('P1D') <> b.date
        DELETE r
    """).consume()
    tx.run("""
        MATCH (a:Drilling3Day:DailyReport)
        WITH a, a.date + duration('P1D') AS nextDate
        MATCH (b:Drilling3Day:DailyReport {wellcode: a.wellcode, date: nextDate})
        MERGE (a)-[:NEXT_DAY]->(b)
    """).consume()
    expected = {"Well": len(wells), "DailyReport": len(days),
                "Formation": len(formations), "EventCandidate": len(events)}
    expected.update({label: len(rows) for label, (_, rows) in groups.items()})
    actual = {
        row["label"]: row["total"] for row in tx.run("""
            MATCH (n {source_database: 'Drilling3'})
            UNWIND [label IN labels(n) WHERE label IN $labels] AS label
            RETURN label, count(*) AS total
        """, labels=list(expected))
    }
    if any(actual.get(label, 0) != count for label, count in expected.items()):
        raise RuntimeError(f"Drilling3 projection count mismatch: expected {expected}, found {actual}")
    return {"wells": len(wells), "report_days": len(days), "records": sum(len(rows) for _, rows in groups.values()),
            "embeddings_updated": embedded}


def run_transaction(tx, trigger, slot):
    marker = tx.run("""
        MATCH (s:Drilling3Snapshot {database: 'Drilling3'})
        SET s.sync_sequence = coalesce(s.sync_sequence, 0) + 1
        RETURN s.last_scheduled_slot AS last_slot
    """).single()
    if marker is None:
        raise RuntimeError("The connected graph does not have a Drilling3 snapshot")
    if slot is not None and marker["last_slot"] is not None and marker["last_slot"] >= slot:
        return None
    counts = sync_projection(tx, load_source())
    tx.run("""
        MATCH (s:Drilling3Snapshot {database: 'Drilling3'})
        SET s.last_sync_at = datetime(), s.last_sync_trigger = $trigger,
            s.last_scheduled_slot = coalesce($slot, s.last_scheduled_slot),
            s.sync_wells = $wells, s.sync_report_days = $report_days, s.sync_records = $records,
            s.sync_embeddings_updated = $embeddings_updated
    """, trigger=trigger, slot=slot, **counts).consume()
    return counts


def sync_drilling3(trigger, slot=None):
    with get_driver().session() as session:
        counts = session.execute_write(run_transaction, trigger, slot)
    if counts is not None:
        clear_well_code_cache()
    return counts

