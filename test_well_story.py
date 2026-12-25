"""The whole-well summary: rig-up, each hole with its casing and cement, then the directional phase."""

import pytest

from graph_rag import drilling_report, well_story

VERTICAL = "Drilling / Vertical Drilling Time"
DIRECTIONAL = "Drilling / Directional Drilling Time"


def row(day, kind, **fields):
    return {"day": f"2026-04-{day:02}", "kind": kind, "spud": "2026-04-02", "spud_time": "06:30:00",
            "record": fields}


def drill(day, start, end, path=VERTICAL):
    return [row(day, "OperationBlock", activity_path=path, start_time="10:00:00", end_time="20:00:00"),
            row(day, "DailyDepth", fromPoint=float(start), toPoint=float(end))]


WELL = [
    row(1, "OperationBlock", activity_path="Rig Move / Rig Up", start_time="12:00:00", end_time="18:30:00"),
    row(1, "OperationBlock", activity_path="Rig Move / Rig Up", start_time="06:00:00", end_time="12:00:00"),
    *drill(2, 0, 50), row(2, "MudProperties", reportedWeight=65.0),
    *drill(3, 50, 100), row(3, "MudProperties", reportedWeight=68.0),
    row(4, "OperationBlock", activity_path="Casing / Rig Up", start_time="01:00:00", end_time="02:00:00"),
    row(4, "CasingLinerSection", stringType="Casing", stringSize="20", ShoeDepth=60.0),
    row(4, "CasingLinerSection", stringType="Casing", stringSize="20", ShoeDepth=98.0),
    row(5, "CementJob", jobType="Casing", stringSize='20"', cementReturn=30.0, jobFailed=False),
    *drill(6, 100, 900), row(7, "MudProperties", reportedWeight=75.0), *drill(7, 900, 1500),
    row(8, "CasingLinerSection", stringType="Casing", stringSize="13 3/8", ShoeDepth=1495.0),
    row(8, "CementJob", jobType="Casing", stringSize="13-3/8", cementReturn=0.0),
    *drill(10, 1500, 2000), row(10, "MudProperties", reportedWeight=80.0),
    row(11, "DirectionalSection", KOP=2000.0, SideTrack=False),
    *drill(11, 2000, 2300, DIRECTIONAL), *drill(12, 2300, 2900, DIRECTIONAL),
    row(12, "SurveyStation", MD=2850.0, INCL=42.5, AZ=130.0),
    row(13, "CasingLinerSection", stringType="Liner", stringSize="7", ShoeDepth=2895.0),
    row(13, "CementJob", jobType="Liner", stringSize="7", cementReturn=5.0, heightOnLinerLap=12.0),
]


def summary(monkeypatch, rows, question="Give me a summary of this well", start=None):
    monkeypatch.setattr(drilling_report, "effective_wellcode", lambda question, wellcode: wellcode)
    monkeypatch.setattr(drilling_report, "load_report_rows", lambda *_: rows)
    return drilling_report.build_report(question, "AB-123", start, None, 5)


def test_tells_the_well_in_drilling_order(monkeypatch):
    answer = summary(monkeypatch, WELL)["answer"]
    day = lambda number: drilling_report.local_date(f"2026-04-{number:02}")
    assert answer.split("\n\n") == [
        f"The rig was set up on well AB-123 on {day(1)} at 18:30. The well was spudded on {day(2)} at 06:30.",
        f"Drilling of the first hole commenced on {day(2)} using a mud weight of 65 pcf. "
        "The hole was drilled vertically to a depth of 100 m. "
        f"Casing size 20 was run on {day(4)}, with the shoe at 98 m. "
        f"It was cemented on {day(5)}; cement returns were observed (30 bbl).",
        f"Drilling of the second hole commenced on {day(6)} using a mud weight of 75 pcf; first recorded on {day(7)}. "
        "The hole was drilled vertically to a depth of 1,500 m. "
        f"Casing size 13 3/8 was run on {day(8)}, with the shoe at 1,495 m. "
        f"It was cemented on {day(8)}; no cement returns were recorded (0 bbl).",
        f"Drilling of the third hole commenced on {day(10)} using a mud weight of 80 pcf. "
        "The hole was drilled vertically to a depth of 2,000 m. "
        f"Directional drilling began on {day(11)} from a depth of 2,000 m. The kick-off point (KOP) was at 2,000 m. "
        "The maximum angle reached was 42.5 ° at 2,850 m MD. "
        "The third hole was drilled directionally to a depth of 2,900 m. "
        f"Liner size 7 was run on {day(13)}, with the shoe at 2,895 m. "
        f"It was cemented on {day(13)}; cement returns were observed (5 bbl); at the liner top: "
        "cement was present; hardness was not specified (recorded height: 12).",
        "No change to the drilling programme is recorded after directional drilling began.",
    ]


def test_persian_summary_has_the_same_steps(monkeypatch):
    answer = summary(monkeypatch, WELL, "خلاصهٔ عملیات این چاه را بده")["answer"]
    steps = ["برپا شد", "حفرهٔ اول", "وزن گل 65 pcf", "برگشت سیمان مشاهده شد (30 bbl)", "حفرهٔ دوم",
             "برگشت سیمان ثبت نشده است (مقدار 0 bbl)", "حفرهٔ سوم", "(KOP) 2,000 متر", "42.5 درجه", "آستری سایز 7"]
    positions = [answer.index(step) for step in steps]
    assert positions == sorted(positions)


def test_missing_facts_are_named_not_guessed(monkeypatch):
    rows = [{**item, "spud": None} for item in drill(2, 0, 50)]
    answer = summary(monkeypatch, rows)["answer"]
    assert "does not record when the rig was set up" in answer
    assert "the mud weight is not recorded" in answer
    assert "No casing or liner run is recorded for this hole yet" in answer
    assert "spudded" not in answer and "irectional" not in answer


def test_directional_phase_without_casing_reports_programme_changes(monkeypatch):
    rows = [
        *drill(2, 0, 500), *drill(3, 500, 900, DIRECTIONAL),
        row(4, "DirectionalSection", KOP=450.0, SideTrack=True),
        {**row(5, None), "record": None, "summary": "POOH.\nDrilling program was revised by client; hold casing."},
        row(5, "DailyDepth", fromPoint=900.0, toPoint=900.0),
    ]
    answer = summary(monkeypatch, rows)["answer"]
    assert "No casing or liner run is recorded for this hole yet" in answer
    assert "A sidetrack was recorded on" in answer
    assert "mentions a programme change: “Drilling program was revised by client; hold casing.”" in answer
    assert "The maximum angle is not recorded" in answer


def test_tie_back_and_new_cement_job_do_not_add_a_hole(monkeypatch):
    rows = [*WELL, row(14, "CasingLinerSection", stringType="Tie Back", stringSize="9 5/8"),
            row(15, "CementJob", jobType="Top Job", stringSize="20", cementReturn=None)]
    answer = summary(monkeypatch, rows)["answer"]
    assert "fourth hole" not in answer
    assert "Tie Back size 9 5/8 was run" in answer
    assert "Further cement job (Top Job)" in answer.split("\n\n")[1]


def test_a_chosen_period_keeps_the_short_summary(monkeypatch):
    answer = summary(monkeypatch, WELL, start="2026-04-06")["answer"]
    assert "first hole" not in answer and "\n" not in answer


@pytest.mark.parametrize("size, expected", [("9 5/8", 9.625), ('9-5/8"', 9.625), ("9.625", 9.625), ("20", 20), (None, None), ("OTHER", None)])
def test_sizes_match_across_forms(size, expected):
    assert well_story.inches(size) == expected


@pytest.mark.parametrize("line, found", [
    ("DRILLING PROGRAM CHANGED TO VERTICAL", True), ("AS PER REVISED PROGRAMME", True), ("تغییر برنامه حفاری", True),
    ("CHANGED BIT, DRILLED AS PER PROGRAM", False), ("NEW BIT RUN AS PER PROGRAM", False)])
def test_programme_change_wording(line, found):
    assert bool(well_story.PROGRAMME_CHANGE.search(line)) is found


def test_real_activity_names_without_a_rig_up_entry(monkeypatch):
    """CK-033 logs no rig-up: rig service and rig repairs must not be taken for one."""
    rows = [
        row(1, "OperationBlock", activity_path="Drilling / Survey / Rig Service / Rig Service /  /  / "),
        row(1, "OperationBlock", activity_path="Waiting / Contractor Repair / Rig Accessory / Rig Accessory / Top Drive / "),
        *drill(2, 0, 500, "Drilling / Drilling Time / Vertical Drilling Time /  /  / "),
        *drill(3, 500, 700, "Drilling / Drilling Time / Rotary Drilling ( without DHM) /  /  / "),
        *drill(4, 700, 900, "Drilling / Directional Drilling Time / Sliding ( With DHM) /  /  / "),
        *drill(5, 900, 1200, "Drilling / Drilling Time / Rotary Drilling ( with  DHM) /  /  / "),
        row(6, "DirectionalSection", KOP=0.0, SideTrack=False),
    ]
    answer = summary(monkeypatch, [{**item, "started": "2026-03-25"} for item in rows])["answer"]
    day = lambda number: drilling_report.local_date(f"2026-04-{number:02}")
    assert "does not record when the rig was set up on well AB-123. " \
           f"The start date on the well form is {drilling_report.local_date('2026-03-25')}. The well was spudded" in answer
    assert "drilled vertically to a depth of 700 m" in answer
    assert f"Directional drilling began on {day(4)} from a depth of 700 m. " \
           "The kick-off point (KOP) is not recorded on the Directional form." in answer
    assert "drilled directionally to a depth of 1,200 m" in answer
