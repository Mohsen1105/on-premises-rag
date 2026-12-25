"""Build a fresh Neo4j snapshot directly from local Drilling3 SQL Server."""

from __future__ import annotations

import argparse
from calendar import monthrange
from collections import Counter, defaultdict
from contextlib import closing
from datetime import time
from decimal import Decimal
from uuid import uuid4

import jdatetime
import pyodbc

from graph_rag.config import get_settings
from graph_rag.neo4j_client import get_driver
from graph_rag.operation_extraction import extract_event_candidates
from graph_rag.wellcodes import normalize_wellcode
from pipeline.drilling3_source import SOURCES, WELLS
from pipeline.load_graph import setup_schema

# A pooled connection can come back with its old isolation level and an open transaction, which would block
# DDR saves. One connection a day needs no pool.
pyodbc.pooling = False

LOCAL_SQL = "Driver={ODBC Driver 17 for SQL Server};Server=lpc:.;Database=Drilling3;Trusted_Connection=yes;TrustServerCertificate=yes"


def open_source():
    """Connect to the live Drilling3 without making the DDR site's saves wait.

    Reads the rows as they were at one moment (SNAPSHOT) when the database allows it. Otherwise reads
    committed rows and holds no lock after each read; never SERIALIZABLE, which blocks saves until the end.
    If this connection has to wait more than 10 seconds, or meets a deadlock, it gives up and DDR goes on.
    """
    connection = pyodbc.connect(get_settings().rdbms_conn_string or LOCAL_SQL, timeout=5, autocommit=True)
    try:
        connection.timeout = 120
        with closing(connection.cursor()) as cursor:
            cursor.execute("SET DEADLOCK_PRIORITY LOW")
            cursor.execute("SET LOCK_TIMEOUT 10000")
            allowed = cursor.execute(
                "SELECT snapshot_isolation_state FROM sys.databases WHERE database_id = DB_ID()").fetchval()
            level = "SNAPSHOT" if allowed == 1 else "READ COMMITTED"
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")
        connection.autocommit = False
    except Exception:
        connection.close()
        raise
    return connection


def sql_rows(connection, query):
    with closing(connection.cursor()) as cursor:
        cursor.execute(query)
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor]


def report_date(value):
    if value is None:
        return None, None, "missing_date"
    if 1300 <= value.year < 1753:
        day = value.day
        # DDR packs Jalali days that a Gregorian month lacks (31 Tir) as its last day plus seconds; see DrillDate.cs.
        if value.hour == value.minute == 0 and value.second < 8 and day == monthrange(value.year, value.month)[1]:
            day += value.second
        try:
            converted = jdatetime.date(value.year, value.month, day).togregorian()
        except ValueError:
            return None, "PERSIAN", "invalid_persian_date"
        return converted, "PERSIAN", "converted_valid"
    if value.year >= 1753:
        return value.date(), "GREGORIAN", "valid"
    return None, None, "unsupported_date"


def graph_value(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, time):
        return value.isoformat()
    return value


def provenance(table, key, source_wellcode, batch):
    return {
        "source_system": "DDR",
        "source_database": "Drilling3",
        "source_table": table,
        "source_object": f"Drilling3.{table}",
        "source_key": str(key),
        "source_wellcode": source_wellcode,
        "load_batch_id": batch,
        "provenance_status": "source_complete",
    }


def read_snapshot(connection):
    database = sql_rows(connection, "SELECT DB_NAME() AS name")[0]["name"]
    if database.lower() != "drilling3":
        raise ValueError(f"Expected Drilling3, connected to {database}")

    batch = f"drilling3-{uuid4()}"
    wells = {}
    for row in sql_rows(connection, WELLS):
        key = row.pop("Id")
        code = row.pop("WellCode")
        props = {k: graph_value(v) for k, v in row.items() if k not in ("StartDate", "SpudDate", "EndDate")}
        for column in ("StartDate", "SpudDate", "EndDate"):
            props[column[0].lower() + column[1:]] = report_date(row[column])[0]
            props[f"source_{column}"] = row[column].isoformat() if row[column] else None
        wells[key] = {
            **props, **provenance("Drill.BaseForm", key, code, batch),
            "baseFormId": key, "wellcode": normalize_wellcode(code, required=True),
        }
    if not wells or len({well["wellcode"] for well in wells.values()}) != len(wells):
        raise ValueError("Drilling3 needs one unique, populated WellCode per BaseForm")

    groups = {}
    by_day = defaultdict(lambda: defaultdict(list))
    for table, label, relationship, query in SOURCES:
        rows = []
        seen = set()
        for row in sql_rows(connection, query):
            key = row.pop("Id")
            if key in seen:
                raise ValueError(f"Duplicate source key in Drill.{table}: {key}")
            seen.add(key)
            base_form = row.pop("BaseFormId")
            well = wells[base_form]
            raw = row.pop("DrillDate")
            created = row.pop("CreatedDate")
            day, calendar, quality = report_date(raw)
            if day and created and raw.date() == created.date():
                day, quality = None, "suspect_load_time"
            props = {k: graph_value(v) for k, v in row.items()}
            props.update(
                provenance(f"Drill.{table}", key, well["source_wellcode"], batch),
                id=f"Drilling3/{table}/{key}", baseFormId=base_form, wellcode=well["wellcode"],
                date=day, source_date=raw.isoformat() if raw else None,
                source_calendar=calendar, date_quality_status=quality, sourceId=key,
            )
            if label == "OperationBlock":
                props["source_text"] = props["description"]
                props["evidence_text"] = props["description"] or props["activity_path"]
            if day:
                by_day[(base_form, day)][label].append(props)
            rows.append(props)
        groups[label] = (relationship, rows)

    days = []
    formations = []
    events = []
    for (base_form, day), records in sorted(by_day.items()):
        well = wells[base_form]
        depths = records["DailyDepth"]
        operations = sorted(records["OperationBlock"], key=lambda op: (op["start_time"] or "", op["sourceId"]))
        summaries = sorted(records["ReportSummary"], key=lambda row: row["sourceId"])
        for index, operation in enumerate(operations):
            operation.update(block_index=index, block_order=index)
        operations_by_id = {operation["id"]: operation for operation in operations}
        for event in extract_event_candidates(operations):
            operation = operations_by_id[event["operation_block_id"]]
            event.update(provenance(operation["source_table"], operation["source_key"], well["source_wellcode"], batch))
            event.update(source_calendar=operation["source_calendar"], date_quality_status=operation["date_quality_status"])
            events.append(event)
        summary = "\n".join(dict.fromkeys(
            text.strip() for row in summaries
            if (text := row["summary"] or row["summaryDescription"]) and text.strip()
        ))
        operation_text = "\n".join(
            text.strip() for op in operations
            if (text := op["description"] or op["activity_path"]) and text.strip()
        )
        identity = f"{base_form}/{day.isoformat()}"
        examples = depths or summaries or operations or next(rows for rows in records.values() if rows)
        source = examples[0]
        report = {
            **provenance("derived.BaseFormReportDay", identity, well["source_wellcode"], batch),
            "baseFormId": base_form, "wellcode": well["wellcode"], "date": day,
            "source_date": source["source_date"], "source_calendar": source["source_calendar"],
            "date_quality_status": source["date_quality_status"],
            "summary": summary or operation_text or None, "dailyReport": operation_text or summary or None,
            "needsEmbedding": bool(summary or operation_text), "depthRecordCount": len(depths),
            "depthStatus": {0: "missing", 1: "single_record"}.get(len(depths), "multiple_source_records"),
        }
        if len(depths) == 1:
            report.update({key: depths[0][key] for key in ("fromPoint", "toPoint", "morningDepth")})
        for depth in depths:
            for slot in ("First", "Second"):
                formation_id = depth[f"{slot}FormationId"]
                lithology_id = depth[f"{slot}LithologyId"]
                if formation_id is None and lithology_id is None:
                    continue
                key = f'{depth["sourceId"]}/{slot}'
                value = depth[f"{slot}FormationDepth"]
                formations.append({
                    **provenance("Drill.GeneralData", key, well["source_wellcode"], batch),
                    **{field: depth[field] for field in ("wellcode", "date", "source_date", "source_calendar", "date_quality_status")},
                    "recordId": key, "formation_source_id": formation_id,
                    "formationName": depth[f"{slot}FormationName"],
                    "formationCode": depth[f"{slot}FormationAbbreviation"],
                    "lithology_source_id": lithology_id, "lithology": depth[f"{slot}LithologyName"],
                    "depthPoint": value, "source_depth_value": value, "depth_unit": "m",
                    "depth_datum": depth["depth_datum"], "general_data_id": depth["id"],
                })
        days.append(report)
    if not days:
        raise ValueError("No dated Drilling3 records resolved to a report day")
    return batch, list(wells.values()), days, groups, formations, events


def write_records(tx, label, relationship, rows):
    tx.run(f"""
        UNWIND $rows AS row
        MATCH (w:Well {{wellcode: row.wellcode}})
        MERGE (n:Drilling3Record {{id: row.id}})
        SET n += row, n:{label}, n.loaded_at = datetime(), n.retired_at = null
        WITH n, row, w
        OPTIONAL MATCH (n)-[old_owner:ON_WELL]->(old_well)
        WHERE old_well.source_database = 'Drilling3' AND old_well <> w
        DELETE old_owner
        WITH DISTINCT n, row, w
        MERGE (n)-[:ON_WELL]->(w)
        WITH n, row
        OPTIONAL MATCH (old)-[previous:{relationship}]->(n)
        WHERE old.source_database = 'Drilling3'
          AND (row.date IS NULL OR NOT old:DailyReport OR old.date <> row.date OR old.wellcode <> row.wellcode)
        DELETE previous
        WITH DISTINCT n, row
        OPTIONAL MATCH (d:DailyReport {{wellcode: row.wellcode, date: row.date}})
        FOREACH (_ IN CASE WHEN d IS NULL THEN [] ELSE [1] END |
            MERGE (d)-[:{relationship}]->(n))
    """, rows=rows).consume()


def refresh_completion(tx, snapshot):
    _, _, days, groups, _, _ = snapshot
    marker = tx.run("MATCH (s:Drilling3Snapshot {database: 'Drilling3'}) RETURN s.id AS id").single()
    if marker is None:
        raise RuntimeError("A Drilling3 snapshot is required before refreshing completion records")
    completion = ("CasingLinerSection", "CementJob")
    needed_days = {
        (row["wellcode"], row["date"])
        for label in completion for row in groups[label][1] if row["date"] is not None
    }
    required_wells = {row["wellcode"] for label in completion for row in groups[label][1]}
    counters = tx.run("""
        MATCH (w:Well) WHERE w.wellcode IN $codes RETURN count(w) AS wells
    """, codes=sorted(required_wells)).single()
    if counters["wells"] != len(required_wells):
        raise RuntimeError("Completion records reference wells outside the loaded Drilling3 snapshot")
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Well {wellcode: row.wellcode})
        MERGE (w)-[:HAS_DAILY_REPORT]->(d:DailyReport {wellcode: row.wellcode, date: row.date})
        ON CREATE SET d = row, d.loaded_at = datetime()
    """, rows=[row for row in days if (row["wellcode"], row["date"]) in needed_days]).consume()
    for label in completion:
        relationship, rows = groups[label]
        write_records(tx, label, relationship, rows)


def write_snapshot(tx, snapshot):
    batch, wells, days, groups, formations, events = snapshot
    # The unique marker prevents concurrent imports from creating two snapshots.
    tx.run("CREATE (:Drilling3Snapshot {database: 'Drilling3', id: $batch, importedAt: datetime()})",
           batch=batch).consume()
    tx.run("UNWIND $rows AS row CREATE (w:Well) SET w = row, w.loaded_at = datetime()", rows=wells).consume()
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Well {wellcode: row.wellcode})
        CREATE (w)-[:HAS_DAILY_REPORT]->(d:DailyReport)
        SET d = row, d.loaded_at = datetime()
    """, rows=days).consume()
    for label, (relationship, rows) in groups.items():
        write_records(tx, label, relationship, rows)
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Well {wellcode: row.wellcode})-[:HAS_DAILY_REPORT]->(d:DailyReport {date: row.date})
        MATCH (depth:Drilling3Record {id: row.general_data_id})
        CREATE (f:Formation)-[:PENETRATED_IN]->(w)
        SET f = row, f.loaded_at = datetime()
        CREATE (d)-[:IN_FORMATION]->(f), (f)-[:DERIVED_FROM]->(depth)
    """, rows=formations).consume()
    tx.run("""
        UNWIND $rows AS row
        MATCH (w:Well {wellcode: row.wellcode})-[:HAS_DAILY_REPORT]->(d:DailyReport {date: row.date})
        MATCH (o:Drilling3Record {id: row.operation_block_id})
        CREATE (d)-[:HAS_EVENT_CANDIDATE]->(e:EventCandidate)
        SET e = row, e.loaded_at = datetime()
        CREATE (e)-[:EVIDENCED_BY]->(o), (e)-[:ON_WELL]->(w)
    """, rows=events).consume()
    tx.run("""
        MATCH (a:DailyReport)
        WITH a, a.date + duration('P1D') AS nextDate
        MATCH (b:DailyReport {wellcode: a.wellcode, date: nextDate})
        CREATE (a)-[:NEXT_DAY]->(b)
    """).consume()
    counts = tx.run("""
        MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS total
    """).data()
    expected = {"Well": len(wells), "DailyReport": len(days), "Formation": len(formations), "EventCandidate": len(events),
                **{label: len(rows) for label, (_, rows) in groups.items()}}
    actual = {row["label"]: row["total"] for row in counts}
    if any(actual.get(label, 0) != count for label, count in expected.items()):
        raise RuntimeError(f"Snapshot counts differ: {actual} vs {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true", help="Read SQL and print counts without writing Neo4j")
    parser.add_argument("--refresh-completion", action="store_true",
                        help="Add cement jobs and casing details to an existing Drilling3 snapshot")
    args = parser.parse_args()
    with closing(open_source()) as connection:
        snapshot = read_snapshot(connection)
    _, wells, days, groups, formations, events = snapshot
    print(f"Drilling3: {len(wells)} wells, {len(days)} report days, {len(formations)} formation observations, {len(events)} event candidates")
    for label, (_, rows) in groups.items():
        excluded = Counter(row["date_quality_status"] for row in rows if row["date"] is None)
        print(f"{label}: {len(rows)} rows, unlinked to report day: {dict(excluded)}")
    print(f"Report days with multiple depth records: {sum(d['depthRecordCount'] > 1 for d in days)}")
    if args.inspect:
        return
    driver = get_driver()
    with driver.session() as session:
        if args.refresh_completion:
            session.execute_write(refresh_completion, snapshot)
            return
        if session.run("MATCH (n) RETURN count(n) > 0 AS populated").single()["populated"]:
            raise RuntimeError("Drilling3 import requires a fresh, empty Neo4j store")
        session.run("""
            CREATE CONSTRAINT drilling3_snapshot IF NOT EXISTS
            FOR (s:Drilling3Snapshot) REQUIRE s.database IS UNIQUE
        """).consume()
        session.run("""
            CREATE CONSTRAINT drilling3_record IF NOT EXISTS
            FOR (n:Drilling3Record) REQUIRE n.id IS UNIQUE
        """).consume()
    setup_schema(driver)
    with driver.session() as session:
        session.execute_write(write_snapshot, snapshot)


if __name__ == "__main__":
    main()
