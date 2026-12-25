"""Direct answers about mud losses and casing, and which questions they take."""

import asyncio
from types import SimpleNamespace

import pytest

from graph_rag import assistant_mode, drilling_report, well_answers
from test_well_story import FORM_COPIES, RUN, WELL, drill, row, said

OPS = "Drilling / Round Trip"
LOSS = "Which days had mud losses?"


def jalali(day):
    return drilling_report.local_date(f"2026-04-{day:02}")


def ask(monkeypatch, question, rows):
    monkeypatch.setattr(well_answers, "load_report_rows", lambda *_: rows)
    return well_answers.answer_topic(well_answers.question_topic(question), question, "AB-123", None, None, 5)


@pytest.mark.parametrize("question, topic", [
    (LOSS, "loss"), ("Was there any lost circulation?", "loss"), ("در کدام روزها هرزروی گل داشتیم؟", "loss"),
    ("What was the water loss?", None),
    ("When was the casing run and cemented?", "strings"), ("جداری کی رانده و سیمان‌کاری شد؟", "strings"),
    ("Did cement return to surface?", "strings"), ("Which liners were run?", "strings"),
    ("Which days had a casing pressure test?", None), ("When was the cement plug set?", None),
    ("Give me a summary of this well", None), ("Full drilling report for this well", None), ("When did we have stuck pipe?", None)])
def test_topics(question, topic):
    assert well_answers.question_topic(question) == topic


def test_losses_list_only_days_with_a_loss(monkeypatch):
    rows = [
        *drill(2, 0, 500), said(2, OPS, "Cont. drlg, mud parameters out of range, NL-NG"),
        *drill(3, 500, 700), said(3, OPS, "Run in hole W/0-1BPH Loss."), said(3, OPS, "Drlg W/ 10-15 BPH dynamic loss, pump LCM"),
        said(4, OPS, "Circ. W/ 0 BPH mud loss, no loss, no mud losses"),
        said(5, OPS, "Obs. complete loss, pump pill"), said(6, OPS, "Total: 120 bbl mud loss to formation"),
        said(7, OPS, "Prepare loss control material, no gain W/NL.NG"),
        row(8, "FormationLoss", lossBbl=30), row(9, "FormationLoss", lossBbl=0),
    ]
    result = ask(monkeypatch, LOSS, rows)
    assert result["answer"].split("\n") == [
        f"Mud losses are recorded on 4 days of well **AB-123**. The highest rate is 15 BPH, first on {jalali(3)}.",
        f"- **{jalali(3)}**, 10–15 BPH, hole depth 700 m: “Drlg W/ 10-15 BPH dynamic loss, pump LCM”",
        f"- **{jalali(5)}**, complete loss: “Obs. complete loss, pump pill”",
        f"- **{jalali(6)}**, 120 bbl: “Total: 120 bbl mud loss to formation”",
        f"- **{jalali(8)}**, 30 bbl on the Mud form",
    ]
    assert [source["date"] for source in result["sources"]] == ["2026-04-08", "2026-04-06", "2026-04-05", "2026-04-03"]


@pytest.mark.parametrize("text, amount", [
    ("RIH W/0-1BPH Loss.", "0–1 BPH"), ("Drlg w/ 2 bbl/hr static loss", "2 BPH"), ("loss rate: 5-8 bph", "5–8 BPH"),
    ("Losses 40 bbls while circ.", "40 bbl"), ("Partial loss observed", "no amount given"), ("Obs. lost circulation", "lost circulation"),
    ("0 BPH mud loss", None), ("w/o any mud losses", None), ("NL-NG", None), ("mix loss circ. material", None), ("no complete loss", None)])
def test_loss_wording(text, amount):
    records = drilling_report.group_days([said(3, OPS, text)])["2026-04-03"]
    found = well_answers.day_losses(records, drilling_report.ReportLanguage("en"))
    assert (found and found[1]) == amount


def test_no_loss_is_said_plainly(monkeypatch):
    rows = [*drill(2, 0, 500), said(2, OPS, "Drlg W/NL-NG")]
    assert ask(monkeypatch, LOSS, rows)["answer"] == "The daily reports of well **AB-123** record no mud loss (days checked: 1)."
    assert "هرزروی گل ثبت نشده است" in ask(monkeypatch, "در کدام روزها هرزروی گل داشتیم؟", rows)["answer"]


def test_casing_question_gives_run_and_cement_dates_once(monkeypatch):
    lines = ask(monkeypatch, "When was the casing run and cemented?", [*WELL, *FORM_COPIES])["answer"].split("\n")
    assert len(lines) == 4
    assert lines[1].startswith(f'- The 20" casing was run to 98 m ({jalali(4)}). It was cemented on {jalali(5)}. Cement returns were observed')
    assert lines[2].startswith('- The 13 5/8" × 13 3/8" casing')
    assert lines[3] == f'The well also has: 7" liner ({jalali(15)}).'
    stray = row(20, "CasingLinerSection", stringType="Liner", stringSize="10 3/4")
    assert "10 3/4" not in ask(monkeypatch, "When was the casing run?", [*WELL, stray])["answer"]
    assert "10 3/4" in ask(monkeypatch, "When was the liner run?", [*WELL, stray])["answer"]


def test_liner_and_size_questions_pick_their_strings(monkeypatch):
    liner = ask(monkeypatch, "When was the liner run?", WELL)["answer"]
    assert '- The 7" liner was run' in liner and '- The 20"' not in liner
    sized = ask(monkeypatch, "When was the 13 3/8 casing cemented?", WELL)["answer"]
    assert '- The 13 5/8" × 13 3/8" casing' in sized and '- The 20"' not in sized


def test_no_string_recorded(monkeypatch):
    assert "No casing or liner run is recorded" in ask(monkeypatch, "When was the casing run?", drill(2, 0, 100))["answer"]


def test_assistant_uses_the_direct_answer(monkeypatch):
    monkeypatch.setattr(assistant_mode, "effective_wellcode", lambda question, wellcode: wellcode)
    monkeypatch.setattr(well_answers, "load_report_rows", lambda *_: WELL)
    request = SimpleNamespace(question="When was the casing run and cemented?", wellcode="AB-123", date_from=None, date_to=None, limit=5)
    assert "Strings of well **AB-123**" in asyncio.run(assistant_mode.run_assistant_query(request))["answer"]
