"""The whole-well summary: fleet move and rig set-up, each hole with its casing and cement, then the directional phase."""

import pytest

from graph_rag import drilling_report, well_story

VERTICAL = "Drilling / Vertical Drilling Time"
DIRECTIONAL = "Drilling / Directional Drilling Time"


def row(day, kind, **fields):
    return {"day": f"2026-04-{day:02}", "kind": kind, "spud": "2026-04-02", "spud_time": "06:30:00", "started": "2026-03-25",
            "record": fields}


def drill(day, start, end, path=VERTICAL):
    return [row(day, "OperationBlock", activity_path=path, start_time="10:00:00", end_time="20:00:00"),
            row(day, "DailyDepth", fromPoint=float(start), toPoint=float(end))]


RUN = "Drilling / Casing / Liner / Running  / CSG / Liner /  /  / "
CEMENT = "Drilling / Cementing / Liner/Casing Cementing /  /  / "


def said(day, path, text, start="08:00:00"):
    return row(day, "OperationBlock", activity_path=path, start_time=start, description=text)


WELL = [
    *drill(2, 0, 50), row(2, "MudProperties", reportedWeight=65.0),
    *drill(3, 50, 100), row(3, "MudProperties", reportedWeight=68.0),
    said(4, RUN, 'R/U CSG equip, run 20" CSG by 8 jts to 98 m'),
    said(5, CEMENT, 'Test line, mix & pump 500 sxs CMT, OBS. good CMT on surf. W/ full return'),
    *drill(6, 100, 900), row(7, "MudProperties", reportedWeight=75.0), *drill(7, 900, 1500),
    said(8, RUN, 'Run 13-5/8" * 13-3/8" CSG as: 13-5/8" F.Shoe + 2 jts 13-5/8" CSG to 1495 m, set 20 3/4" * 13 3/8" casing hanger'),
    said(9, CEMENT, 'Mix and pump 900 sxs CMT, displace same, no cement return to surface. Lead CMT surf. sample: hard'),
    *drill(12, 1500, 2000), row(12, "MudProperties", reportedWeight=80.0),
    row(13, "DirectionalSection", KOP=2000.0, SideTrack=False),
    *drill(13, 2000, 2300, DIRECTIONAL), *drill(14, 2300, 2900, DIRECTIONAL),
    row(14, "SurveyStation", MD=2850.0, INCL=42.5, AZ=130.0),
    said(15, RUN, 'R/U CSG running equip'),
    said(15, RUN, 'M/U 7" F.SHOE + 1 jt 7" LNR, cont. run 7" LNR follow by 5" DP to 2895 mt', "10:00:00"),
    said(16, CEMENT, 'Batch mixed slurry, stopped CMT job, dumped same'),
    said(17, CEMENT, 'Mixed & pumped 46 bbl slurry, back flow: no return'),
]
FORM_COPIES = [
    row(day, kind, **fields) for day in (18, 19, 20) for kind, fields in (
        ("CasingLinerSection", {"stringType": "Liner", "stringSize": "7", "ShoeDepth": 2894.0}),
        ("CementJob", {"jobType": "Liner", "stringSize": "7", "cementReturn": 0.0, "heightOnLinerLap": 0.0}))
]


def summary(monkeypatch, rows, question="Give me a summary of this well", start=None):
    monkeypatch.setattr(drilling_report, "effective_wellcode", lambda question, wellcode: wellcode)
    monkeypatch.setattr(drilling_report, "load_report_rows", lambda *_: rows)
    return drilling_report.build_report(question, "AB-123", start, None, 5)


def test_tells_the_well_in_drilling_order(monkeypatch):
    answer = summary(monkeypatch, WELL)["answer"]
    day = lambda number: drilling_report.local_date(f"2026-04-{number:02}")
    assert answer.split("\n\n") == [
        f"The fleet began moving to the location of well AB-123 on {drilling_report.local_date('2026-03-25')}. "
        f"The rig was set up on well AB-123 on {day(2)} at 06:30 (spud).",
        f"Drilling of the first hole commenced on {day(2)} using a mud weight of 65 pcf. "
        "The hole was drilled vertically to a depth of 100 m. "
        f'The 20" casing was run to 98 m ({day(4)}). It was cemented on {day(5)}. '
        "Cement returns were observed (time log: “Test line, mix & pump 500 sxs CMT, OBS. good CMT on surf. W/ full return”).",
        f"Drilling of the second hole commenced on {day(6)}; the first mud weight recorded was 75 pcf, on {day(7)}. "
        "The hole was drilled vertically to a depth of 1,500 m. "
        f'The 13 5/8" × 13 3/8" casing was run to 1,495 m ({day(8)}). It was cemented on {day(9)}. '
        "No cement returns were observed (time log: “Mix and pump 900 sxs CMT, displace same, "
        "no cement return to surface. Lead CMT surf. sample: hard”).",
        f"Drilling of the third hole commenced on {day(12)} using a mud weight of 80 pcf. "
        "The hole was drilled vertically to a depth of 2,000 m. "
        f"Directional drilling began on {day(13)} from a depth of 2,000 m. The kick-off point (KOP) was at 2,000 m. "
        f"The maximum angle reached in the well was 42.5 ° at 2,850 m MD ({day(14)}). "
        "The third hole was drilled directionally to a depth of 2,900 m. "
        f'The 7" liner was run to 2,895 m ({day(15)}). It was cemented on {day(17)}. '
        "The amount of cement on the liner lap is not recorded.",
        "No change to the drilling programme is recorded after directional drilling began.",
    ]


def test_persian_summary_has_the_same_steps(monkeypatch):
    answer = summary(monkeypatch, WELL, "خلاصهٔ عملیات این چاه را بده")["answer"]
    steps = ["برپا شد", "حفرهٔ اول", "وزن گل 65 pcf", "برگشت سیمان به سطح مشاهده شد", "حفرهٔ دوم",
             "برگشت سیمان به سطح مشاهده نشد", "حفرهٔ سوم", "(KOP) 2,000 متر", "42.5 درجه", "آستری 7\"", "(liner lap) ثبت نشده است"]
    positions = [answer.index(step) for step in steps]
    assert positions == sorted(positions)


def test_missing_facts_are_named_not_guessed(monkeypatch):
    rows = [{**item, "spud": None, "started": None} for item in drill(2, 0, 50)]
    answer = summary(monkeypatch, rows)["answer"]
    assert answer.startswith("The date the rig was set up on well AB-123 (spud) is not recorded.")
    assert "the mud weight is not recorded" in answer
    assert "No casing or liner run is recorded for this hole yet" in answer
    assert "fleet" not in answer and "irectional" not in answer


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
    assert "mentions a programme change: “POOH. Drilling program was revised by client; hold casing.”" in answer
    assert "The maximum angle is not recorded" in answer


def test_rows_copied_from_day_to_day_count_once(monkeypatch):
    answer = summary(monkeypatch, [*WELL, *FORM_COPIES])["answer"]
    assert answer.count("cemented on") == 3
    assert answer.count('7" liner') == 1 and "run to 2,894 m" in answer  # the form's shoe depth
    assert "0 bbl" not in answer and "Casing form also" not in answer


def test_tie_back_and_drilled_out_shoe_are_not_a_new_hole(monkeypatch):
    rows = [*WELL, *drill(18, 2900, 2902, DIRECTIONAL),
            said(24, RUN, 'Run 7" tie back liner: seal nipple + 2 jts 7" liner to 652m'),
            said(25, CEMENT, 'Mix & pump 290 sxs CMT'),
            *drill(26, 2902, 3500, DIRECTIONAL),
            said(28, RUN, 'Run 4 1/2" guide shoe + 55 jts 4 1/2" slotted LNR, cont. run 4-1/2" * 5" liner to 3300 m, OBS. string stuck at 3300 m')]
    paragraphs = summary(monkeypatch, rows)["answer"].split("\n\n")
    assert paragraphs[4].startswith('The 7" tie-back was run (') and "lap" not in paragraphs[4]
    assert paragraphs[5].startswith(f"Drilling of the fourth hole commenced on {drilling_report.local_date('2026-04-26')}; "
                                    "the mud weight is not recorded. "
                                    "The fourth hole was drilled directionally to a depth of 3,500 m. "
                                    'The 4 1/2" × 5" liner was run to 3,300 m')
    assert "reports the string stuck: “" in paragraphs[5] and "No cement job is recorded for it." in paragraphs[5]


def test_liner_lap_comes_from_the_form_or_the_time_log(monkeypatch):
    form = row(18, "CementJob", jobType="Liner", stringSize="7", cementReturn=0.0, heightOnLinerLap=45.0)
    assert "cement height on the liner lap is 45 m" in summary(monkeypatch, [*WELL, form])["answer"]
    log = said(18, "Drilling / Drill Out / Cement", 'RIH to 2010 m, tag CMT 30 m above liner top, drill out same')
    assert "says: “RIH to 2010 m, tag CMT 30 m above liner top, drill out same”" in summary(monkeypatch, [*WELL, log])["answer"]


def test_first_mud_weight_from_a_later_remark_keeps_its_own_date(monkeypatch):
    rows = [*drill(2, 0, 50), said(2, "Drilling / Mixing", "Make 132 pcf mud in reserve tank"),
            *drill(3, 50, 90), said(3, "Drilling / Circulation", "Cont. circ & increase MW F/78to 80 pcf as program")]
    expected = f"commenced on {drilling_report.local_date('2026-04-02')}; the first mud weight recorded was 78 pcf, on " \
               f"{drilling_report.local_date('2026-04-03')}, from the time log."
    assert expected in summary(monkeypatch, rows)["answer"]


def test_tagging_a_bare_liner_lap_is_reported_without_cement(monkeypatch):
    rows = [*WELL, said(18, "Drilling / Round Trip", 'RIH to 2010 m, tagged 7" L.Lap w/5 klb'),
            said(19, "Drilling / Back Reaming", "W&R to 2850 mt, tagged CMT")]
    answer = summary(monkeypatch, rows)["answer"]
    assert "with no cement mentioned there: “RIH to 2010 m, tagged 7\" L.Lap w/5 klb”" in answer
    assert "2850 mt" not in answer  # cement inside the liner is not cement at its lap


def test_displacement_mud_stands_in_when_no_weight_was_recorded(monkeypatch):
    rows = [*drill(2, 0, 100), said(4, RUN, 'Run 20" CSG to 98 m'),
            said(5, CEMENT, "Pump 60 bbl 90 pcf spacer, mix & pump 500 sxs CMT (118 pcf), displace by 83 pcf mud, "
                            "got return net CMT on surface")]
    answer = summary(monkeypatch, rows)["answer"]
    assert "the mud weight is not recorded. The mud weighed 83 pcf when this hole was later cemented (time log)." in answer
    assert "Cement returns were observed" in answer


def test_kop_written_in_the_reports_is_used_when_the_form_has_none(monkeypatch):
    rows = [*drill(2, 0, 500), said(3, "Waiting / Other", "Wait on diesel. Confirm K.O.P by geologist @ 500 m"),
            said(4, "Waiting / Other", "Confirm K.O.P by geologist @ 500 m, NL-NG"),
            *drill(4, 500, 900, DIRECTIONAL), row(5, "DirectionalSection", KOP=0.0, SideTrack=False)]
    expected = "Wait on diesel. Confirm K.O.P by geologist @ 500 m"
    assert f"(KOP) was at 500 m (report of {drilling_report.local_date('2026-04-03')}: “{expected}”)" in summary(monkeypatch, rows)["answer"]
    assert "Kickoff point (KOP): 500 m" in summary(monkeypatch, rows, "Full drilling report for this well")["answer"]


def test_full_report_lists_each_string_once(monkeypatch):
    answer = summary(monkeypatch, [*WELL, *FORM_COPIES], "Full drilling report for this well")["answer"]
    casing = answer.split("#### Casing, liners, and cementing")[1]
    assert casing.count("- ") == 3 and casing.count('7" liner') == 1
    assert "Cement returns: **0**" not in casing


def test_full_report_folds_copied_form_rows_when_the_log_has_no_run(monkeypatch):
    answer = summary(monkeypatch, [*drill(2, 0, 100), *FORM_COPIES], "Full drilling report for this well")["answer"]
    assert answer.count("**Liner**. Size: 7.") == 1 and answer.count("(3 entries)") == 2


def test_wells_without_a_logged_run_use_the_forms(monkeypatch):
    rows = [*drill(2, 0, 100), row(4, "CasingLinerSection", stringType="Casing", stringSize="20", ShoeDepth=98.0),
            row(5, "CementJob", jobType="Casing", stringSize='20"', cementReturn=30.0)]
    answer = summary(monkeypatch, rows)["answer"]
    assert 'The 20" casing was run to 98 m' in answer and "Cement returned to surface (30 bbl)." in answer


def test_form_entry_without_a_logged_run_is_set_apart(monkeypatch):
    rows = [*WELL, row(20, "CasingLinerSection", stringType="Liner", stringSize="10 3/4", ShoeDepth=2380.0)]
    assert 'running was not found in the time log: 10 3/4" liner.' in summary(monkeypatch, rows)["answer"]


def test_mud_weight_can_come_from_a_drilling_remark(monkeypatch):
    rows = [row(2, "OperationBlock", activity_path=VERTICAL, description='Drld 26" hole f/ 0 to 50 m, MW: 66 pcf'),
            row(2, "DailyDepth", fromPoint=0.0, toPoint=50.0)]
    assert "using a mud weight of 66 pcf, from the time log." in summary(monkeypatch, rows)["answer"]


@pytest.mark.parametrize("text, returned", [
    ("cont. displace by mud while get Neat slurry on surf.", True), ("OBS. after pump 150 bbl CMT ,return contaminate CMT", True),
    ("without cement return to surface", False), ("CMT return: nil", False),
    ("Lead CMT surf. sample: hard", None), ("Check back flow \"no return\", POOH", None), ("Rec. remaining CMT, NL-NG", None)])
def test_cement_return_wording(text, returned):
    negative, positive = well_story.NO_RETURN.search(text), well_story.RETURNED.search(text)
    assert (False if negative else True if positive else None) is returned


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


def test_real_activity_names(monkeypatch):
    rows = [
        row(1, "OperationBlock", activity_path="Drilling / Survey / Rig Service / Rig Service /  /  / "),
        row(1, "OperationBlock", activity_path="Waiting / Contractor Repair / Rig Accessory / Rig Accessory / Top Drive / "),
        *drill(2, 0, 500, "Drilling / Drilling Time / Vertical Drilling Time /  /  / "),
        *drill(3, 500, 700, "Drilling / Drilling Time / Rotary Drilling ( without DHM) /  /  / "),
        *drill(4, 700, 900, "Drilling / Directional Drilling Time / Sliding ( With DHM) /  /  / "),
        *drill(5, 900, 1200, "Drilling / Drilling Time / Rotary Drilling ( with  DHM) /  /  / "),
        row(6, "DirectionalSection", KOP=0.0, SideTrack=False),
    ]
    answer = summary(monkeypatch, rows)["answer"]
    day = lambda number: drilling_report.local_date(f"2026-04-{number:02}")
    assert "drilled vertically to a depth of 700 m" in answer
    assert f"Directional drilling began on {day(4)} from a depth of 700 m. " \
           "The kick-off point (KOP) is not recorded." in answer
    assert "drilled directionally to a depth of 1,200 m" in answer
