"""Tests for CSV import of custom graph objects."""

from __future__ import annotations

import pytest

from graph_rag.file_ingest import FileParseError
from graph_rag.object_csv import csv_template, parse_objects_csv


def test_csv_template_formation():
    tpl = csv_template("Formation")
    assert "WellCode,fDate,Serial,DepthPoint,FormationCode,FormationName,LithologyName" in tpl
    assert "Asmari" in tpl


def test_parse_formation_ddr_headers():
    csv_bytes = (
        "WellCode,fDate,Serial,DepthPoint,FormationCode,FormationName,LithologyName\n"
        "GS-004,1929-07-28,1,1200.0,FRM-001,Asmari,Limestone\n"
    ).encode()
    rows = parse_objects_csv("Formation", "formations.csv", csv_bytes)
    assert len(rows) == 1
    p = rows[0].properties
    assert p["formationCode"] == "FRM-001"
    assert p["formationName"] == "Asmari"
    assert p["lithology"] == "Limestone"
    assert p["depthPoint"] == "1200.0"
    assert p["recordId"] == "GS-004|1929-07-28|1|"
    assert len(rows[0].links) == 2  # Well + DailyReport


def test_parse_lesson_with_links():
    csv_bytes = (
        "id,title,text,linkWellcode,linkReportWellcode,linkReportDate\n"
        "L-CSV-1,Test lesson,Body text here.,GS-004,GS-004,1929-07-28\n"
    ).encode()
    rows = parse_objects_csv("Lesson", "lessons.csv", csv_bytes)
    assert len(rows) == 1
    assert rows[0].properties["id"] == "L-CSV-1"
    assert len(rows[0].links) == 2
    rels = {(l.rel_type, l.target_label) for l in rows[0].links}
    assert ("ABOUT_WELL", "Well") in rels
    assert ("LEARNED_FROM", "DailyReport") in rels


def test_parse_snake_case_headers():
    csv_bytes = (
        "id,title,text,link_wellcode\n"
        "L-2,T,Long enough text body.,AJ-044\n"
    ).encode()
    rows = parse_objects_csv("Lesson", "x.csv", csv_bytes)
    assert rows[0].links[0].target_key["wellcode"] == "AJ-044"


def test_parse_rejects_empty_file():
    with pytest.raises(FileParseError):
        parse_objects_csv("Lesson", "empty.csv", b"id,title,text\n")


def test_parse_rejects_rows_without_link():
    # Rows have all properties but NO link column → every object must be linked
    csv_bytes = (
        "id,title,text\n"
        "L-NOLINK,Test,Long enough body text.\n"
    ).encode()
    with pytest.raises(FileParseError):
        parse_objects_csv("Lesson", "nolink.csv", csv_bytes)


def test_parse_unknown_label():
    with pytest.raises(FileParseError):
        parse_objects_csv("NotAType", "x.csv", b"a,b\n1,2\n")
