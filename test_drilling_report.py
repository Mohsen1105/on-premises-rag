"""Exercise report boundaries around source evidence and ambiguous depths."""

from graph_rag import drilling_report


def record(day, kind, key, **fields):
    return {
        "day": day, "kind": kind, "spud": "2026-04-03",
        "record": {"source_table": f"Drill.{kind}", "source_key": key, **fields},
    }


def report(monkeypatch, question, rows, limit=1, start=None):
    monkeypatch.setattr(drilling_report, "effective_wellcode", lambda question, wellcode: wellcode)
    monkeypatch.setattr(drilling_report, "load_report_rows", lambda *_: rows)
    return drilling_report.build_report(question, "AB-123", start, None, limit)


def test_engineering_report_uses_same_survey_station_and_preserves_cement_zero(monkeypatch):
    rows = [
        record("2026-04-03", "SurveyStation", "1", MD=700.0, INCL=25.0, AZ=0.0),
        record("2026-04-04", "SurveyStation", "2", MD=890.0, INCL=18.0, AZ=120.0),
        record("2026-04-04", "CementJob", "3", jobType="Liner", stringSize="7",
               cementReturn=0, heightOnLinerLap=None, jobFailed=False),
    ]
    result = report(monkeypatch, "گزارش کامل مهندسی حفاری را بده", rows)
    assert result["status"] == "success"
    assert len(result["sources"]) == 1
    assert result["context_count"] == 2
    assert "حداکثر زاویهٔ ثبت‌شده **25 درجه** در عمق MD 700 متر" in result["answer"]
    assert "آزیموت همان ایستگاه **0 درجه**" in result["answer"]
    assert "سیمان برگشتی **0**" in result["answer"]
    assert "ارتفاع سیمان روی هم‌پوشانی آستری **ثبت نشده**" in result["answer"]


def test_mixed_drilling_and_conflicting_depth_do_not_assign_depth(monkeypatch):
    day = "2026-04-03"
    rows = [
        record(day, "OperationBlock", "1", activity_path="Drilling / Vertical Drilling Time"),
        record(day, "OperationBlock", "2", activity_path="Drilling / Directional Drilling Time"),
        record(day, "DailyDepth", "3", fromPoint=1000, toPoint=2000),
        record(day, "DailyDepth", "4", fromPoint=2000, toPoint=3100),
    ]
    result = report(monkeypatch, "گزارش کامل مهندسی حفاری را بده", rows)
    assert "عمق روزانه بین دو نوع حفاری تفکیک نشده" in result["answer"]
    assert "چند رکورد عمق" in result["answer"]
    assert "3,100" not in result["answer"]


def test_cement_question_focuses_report_on_completion():
    assert drilling_report.report_sections("وضعیت سیمان برگشتی آستری چه بود؟") == {"casing", "cement"}


def test_english_report_and_source_days_hide_database_references(monkeypatch):
    row = record("2026-04-04", "CementJob", "17", jobType="Liner", cementReturn=0,
                 cementQuality="Reviewed against Drill.SurveyData#103")
    result = report(monkeypatch, "Show a detailed drilling operations report", [row])
    assert result["language"] == "en"
    assert "Drilling engineering report for well AB-123" in result["answer"]
    assert "Cement returns: **0**" in result["answer"]
    assert result["sources"][0]["summary"] == "Cement jobs (1)"
    assert "Drill." not in str(result)


def test_persian_report_preserves_language_with_latin_well_code(monkeypatch):
    row = record("2026-04-04", "CementJob", "17", jobType="Liner", cementReturn=0)
    result = report(monkeypatch, "گزارش مهندسی چاه AB-123", [row])
    assert result["language"] == "fa"
    assert "سیمان‌کاری آستری" in result["answer"]
    assert result["sources"][0]["summary"] == "نتیجهٔ سیمان‌کاری (1)"
    assert "Drill." not in str(result)


def test_hides_database_references_in_saved_report():
    assert drilling_report.clean_report_text("Report `Drill.SurveyData#103`") == "Report"



def test_summary_is_one_paragraph_and_uses_recorded_milestones(monkeypatch):
    first, second, third = "2026-04-03", "2026-04-04", "2026-04-05"
    rows = [
        record(first, "OperationBlock", "1", activity_path="Drilling / Vertical Drilling Time"),
        record(first, "DailyDepth", "2", fromPoint=100, toPoint=1000),
        record(first, "MudProperties", "3", reportedWeight=75),
        record(second, "OperationBlock", "4", activity_path="Drilling / Directional Drilling Time"),
        record(second, "DailyDepth", "5", fromPoint=1000, toPoint=1800),
        record(second, "SurveyStation", "6", MD=1700, INCL=25, AZ=130),
        record(third, "CasingLinerSection", "7", stringType="Liner", stringSize="7"),
        record(third, "CementJob", "8", jobType="Liner", stringSize="7", cementReturn=0, heightOnLinerLap=12),
    ]
    fa = report(monkeypatch, "خلاصه", rows, start="2026-04-01")["answer"]
    en = report(monkeypatch, "Summarize the drilling operations", rows, start="2026-04-01")["answer"]
    assert "\n" not in fa and "\n" not in en
    assert fa.index("حفاری عمودی") < fa.index("حفاری جهت‌دار") < fa.index("آستری سایز 7")
    assert "از عمق 100 تا 1,000 متر" in fa and "وزن گل 75" in fa
    assert "25 درجه با آزیموت 130 درجه" in fa
    assert "برگشت سیمان 0" in fa and "روی لبهٔ آستری: سیمان وجود داشت" in fa and "ارتفاع ثبت‌شده: 12" in fa
    assert "maximum survey inclination was 25 °" in en and "cement returns 0" in en


def test_summary_does_not_attribute_other_days_mud_to_vertical_drilling(monkeypatch):
    rows = [
        record("2026-04-03", "OperationBlock", "1", activity_path="Drilling / Vertical Drilling Time"),
        record("2026-04-04", "MudProperties", "2", reportedWeight=75),
    ]
    answer = report(monkeypatch, "خلاصه", rows, start="2026-04-01")["answer"]
    assert "وزن گل ثبت‌نشده" in answer
    assert "75" not in answer



def test_liner_top_reports_hard_soft_and_explicit_absence():
    fa = drilling_report.ReportLanguage("fa")
    en = drilling_report.ReportLanguage("en")
    assert "وجود داشت و سخت بود" in drilling_report.liner_lap_status(
        {"cementQuality": "Shoe track: soft; top of liner: hard", "heightOnLinerLap": 8}, fa
    )
    assert "present and soft" in drilling_report.liner_lap_status(
        {"cementQuality": "روی لبهٔ آستری: سیمان نرم بود"}, en
    )
    assert "no cement was explicitly reported" in drilling_report.liner_lap_status(
        {"cementQuality": "Liner lap: no cement", "heightOnLinerLap": 0}, en
    )


def test_zero_and_unassigned_shoe_track_quality_do_not_prove_presence():
    lang = drilling_report.ReportLanguage("fa")
    for note in ("", "Shoe track: hard"):
        summary = drilling_report.liner_lap_status({"heightOnLinerLap": 0, "cementQuality": note}, lang)
        assert "وجود سیمان تأیید نشده" in summary
        assert "ارتفاع ثبت‌شده: 0" in summary
        assert "سخت بود" not in summary
    combined = drilling_report.liner_lap_status({"heightOnLinerLap": 3, "cementQuality": "Hard"}, lang)
    assert "محل مشخص نیست" in combined


def test_summary_includes_recent_liner_when_latest_cement_job_is_casing(monkeypatch):
    rows = [
        record("2026-04-04", "CementJob", "1", jobType="Liner", stringSize="7",
               cementQuality="Liner lap: soft"),
        record("2026-04-05", "CementJob", "2", jobType="Casing", stringSize="9 5/8",
               cementReturn=2),
    ]
    answer = report(monkeypatch, "خلاصه", rows, start="2026-04-01")["answer"]
    assert "جداری سایز 9 5/8" in answer
    assert "آستری سایز 7" in answer and "وجود داشت و نرم بود" in answer
    assert "\n" not in answer

