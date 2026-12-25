"""Direct answers to common questions about one well, from recorded facts instead of similar-looking reports.

- mud losses: the days with a loss, how much, and the words of the report;
- casing, liner and cement: when each string was run and cemented.

A report that says NL-NG (no loss, no gain) mentions losses without having one, which the search by meaning
cannot tell apart; here a day counts only when an amount above zero or a named loss is written.
"""

from __future__ import annotations

from datetime import date
import re

from graph_rag.drilling_report import (
    REPORT_REQUEST, ReportLanguage, clean_report_text, day_sources, group_days, load_report_rows, local_date,
    measured_depths, positive, report_language, wants_summary,
)
from graph_rag.well_story import (
    SIZE, attach_cement, casing_strings, excerpt, inches, report_texts, string_name, string_sentences,
    unconfirmed_sentence,
)

MAX_LINES = 40

LOSS_QUESTION = re.compile(r"\bloss(?:es)?\b|\blost\s+(?:circulation|mud|returns?)\b|\blosing\s+(?:mud|returns?)\b|هرز[\s\u200c]*رو|اتلاف[\s\u200c]*گل", re.I)
OTHER_LOSS = re.compile(r"\b(?:water|fluid|pressure|time|weight)\s+loss", re.I)
CASING = re.compile(r"\b(?:casings?|csg)\b|جداری", re.I)
LINER = re.compile(r"\b(?:liners?|lnr)\b|tie[\s-]*back|آستری|لاینر|تای[\s\u200c]*بک", re.I)
CEMENT_JOB = re.compile(r"\b(?:cement(?:ed|ing)?|cmt)\b|سیمان", re.I)
STRING_FACT = re.compile(
    r"\b(?:when|date|which|what|run|ran|set|cemented|returns?|lap|depth|shoe|size|sizes|strings?|list|many)\b"
    r"|(?<!\w)کی(?!\w)|چه[\s\u200c]*زمان|کدام|تاریخ|ران(?:ده|دن)|سیمان[\s\u200c]*کاری|برگشت|عمق|کفشک|سایز|چند|فهرست|هم[\s\u200c]*پوشانی", re.I)
OTHER_STRING_TOPIC = re.compile(r"\b(?:pressure|test(?:s|ed|ing)?|cit|leak\w*|annul\w*|plugs?|squeeze|damag\w*|repair\w*)\b|فشار|تست|آزمایش|نشت|پلاگ", re.I)

NUMBER = r"(?<![\d.,])(?<!\d/)(\d+(?:\.\d+)?)"
UNIT = r"(bph|bbls?\s*/\s*(?:hrs?|hours?|h)|bbls?)"
KIND = r"(?:(?:of|mud|dynamic|static|total|partial|formation|seepage|down\s?hole)\s+){0,3}"
AMOUNT = re.compile(
    rf"{NUMBER}(?:\s*(?:-|–|~|to)\s*(\d+(?:\.\d+)?))?\s*{UNIT}\.?\s*{KIND}loss(?:es)?\b", re.I)
AMOUNT_AFTER = re.compile(
    rf"\bloss(?:es)?(?:\s+rate)?\s*(?:[:=@~]|of|was|is|about|rate|\s)*{NUMBER}(?:\s*(?:-|–|~|to)\s*(\d+(?:\.\d+)?))?\s*{UNIT}", re.I)
NAMED = re.compile(
    r"\b(complete|total|severe|partial|seepage|heavy|dynamic|static|mud)\s+loss(?:es)?\b(?!\s*(?:control|material|calc\w*|rate))"
    r"|\blost\s+(?:circ\w*|returns?)\b(?!\s*(?:material|control))", re.I)
NEGATED = re.compile(r"\b(?:no|without|w/o|nil|zero|any|if|in\s+case\s+of|avoid|prevent|cured?)\s+(?:\w+\s+){0,2}$|(?<![\d.])0\s*(?:bph|bbls?)\s*$", re.I)
GRAVE = re.compile(r"complete|total|severe|lost", re.I)


def question_topic(question):
    """"loss", "strings", or None when the question is not one of these."""
    text = (question or "").replace("ي", "ی").replace("ك", "ک")
    if LOSS_QUESTION.search(text) and not OTHER_LOSS.search(text):
        return "loss"
    if (CASING.search(text) or LINER.search(text) or CEMENT_JOB.search(text)) and not OTHER_STRING_TOPIC.search(text) \
            and not REPORT_REQUEST.search(text) and (STRING_FACT.search(text) or wants_summary(text)):
        return "strings"
    return None


def day_losses(records, lang):
    """(highest rate, amounts as text, quote) of one day, or None."""
    rates, volumes, names = [], [], []
    for text in report_texts(records):
        for pattern in (AMOUNT, AMOUNT_AFTER):
            for match in pattern.finditer(text):
                low, high = float(match.group(1)), float(match.group(2) or match.group(1))
                if max(low, high) > 0:
                    hourly = not re.fullmatch(r"bbls?", match.group(3), re.I)
                    (rates if hourly else volumes).append((max(low, high), min(low, high), excerpt(text, match)))
        for match in NAMED.finditer(text):
            if not NEGATED.search(text[:match.start()]):
                names.append((match.group(0).lower(), excerpt(text, match)))
    form = sum(positive(row.get("lossBbl")) or 0 for row in records["FormationLoss"])
    complete = max((positive(row.get("completeLoss")) or 0 for row in records["MudProperties"]), default=0)
    if not (rates or volumes or names or form or complete):
        return None

    def amount(items, unit):
        high, low, _ = max(items)
        return lang.number(high, unit) if low == high else f"{lang.number(low)}–{lang.number(high, unit)}"

    parts = []
    if rates:
        parts.append(amount(rates, "BPH"))
    if volumes:
        parts.append(amount(volumes, "bbl"))
    if form:
        parts.append(lang.text("{value} در فرم گل", "{value} on the Mud form", value=lang.number(form, "bbl")))
    if complete:
        parts.append(lang.text("هرزروی کامل در عمق {depth} در فرم گل", "complete loss at {depth} on the Mud form",
                               depth=lang.number(complete, lang.metres)))
    parts += dict.fromkeys(name for name, _ in names if GRAVE.match(name))
    if not parts:
        parts.append(lang.text("بدون مقدار", "no amount given"))
    quote = max(rates)[2] if rates else max(volumes)[2] if volumes else names[0][1] if names else None
    return max(rates)[0] if rates else 0, lang.separator.join(parts), quote


def loss_answer(code, days, lang):
    text = lang.text
    found = {day: loss for day, records in days.items() if (loss := day_losses(records, lang))}
    if not found:
        return text("در گزارش‌های روزانهٔ چاه **{code}** هرزروی گل ثبت نشده است (روزهای بررسی‌شده: {count}).",
                    "The daily reports of well **{code}** record no mud loss (days checked: {count}).",
                    code=code, count=len(days)), found
    lines = [text("هرزروی گل در {count} روز از گزارش‌های چاه **{code}** ثبت شده است.",
                  "Mud losses are recorded on {count} days of well **{code}**.", code=code, count=len(found))
             if len(found) > 1 else
             text("هرزروی گل در یک روز از گزارش‌های چاه **{code}** ثبت شده است.",
                  "Mud losses are recorded on one day of well **{code}**.", code=code)]
    worst = max(found, key=lambda day: found[day][0])
    if found[worst][0] and len(found) > 1:
        lines[0] += text(" بیشترین نرخ {rate} است، نخستین بار در {day}.", " The highest rate is {rate}, first on {day}.",
                         rate=lang.number(found[worst][0], "BPH"), day=local_date(worst))
    for day, (_, amounts, quote) in list(found.items())[:MAX_LINES]:
        depth = max((row["toPoint"] for row in measured_depths([days[day]])), default=None)
        line = f"- **{local_date(day)}**{text('، ', ', ')}{amounts}"
        if positive(depth):
            line += text("، عمق چاه {depth}", ", hole depth {depth}", depth=lang.number(depth, lang.metres))
        lines.append(line + (text(": «{quote}»", ": “{quote}”", quote=quote) if quote else ""))
    if len(found) > MAX_LINES:
        lines.append(text("و {count} روز دیگر؛ برای دیدن آن‌ها بازهٔ کوتاه‌تری انتخاب کنید.",
                          "And {count} more days; choose a shorter period to see them.", count=len(found) - MAX_LINES))
    return "\n".join(lines), found


def strings_answer(question, code, days, lang):
    text = lang.text
    strings, unconfirmed = casing_strings(days)
    attach_cement(days, strings)
    if not strings:
        return text("در گزارش‌های چاه **{code}** راندن جداری یا آستری ثبت نشده است.",
                    "No casing or liner run is recorded in the reports of well **{code}**.", code=code), []
    def wanted(string):
        return True

    size = re.search(rf"({SIZE})\s*[\"”″]?\s*(?:casing|csg|liner|lnr|tie)", question, re.I)
    if size and any(inches(size.group(1)) in string["sizes"] for string in strings):
        def wanted(string):
            return inches(size.group(1)) in string["sizes"]
    elif CASING.search(question) and not LINER.search(question):
        def wanted(string):
            return string["kind"] == "casing"
    elif LINER.search(question) and not CASING.search(question):
        def wanted(string):
            return string["kind"] != "casing"
    asked = [string for string in strings if wanted(string)]
    others = [string for string in strings if not wanted(string)]
    unconfirmed = [string for string in unconfirmed if wanted(string)]
    lines = [text("رشته‌های چاه **{code}** به ترتیب راندن:", "Strings of well **{code}**, in running order:", code=code)
             if asked else text("چنین رشته‌ای در گزارش‌های چاه **{code}** ثبت نشده است.",
                                "No such string is recorded in the reports of well **{code}**.", code=code)]
    lines += ["- " + " ".join(string_sentences(string, lang)) for string in asked]
    if others:
        lines.append(text("رشته‌های دیگر این چاه: {names}.", "The well also has: {names}.",
                          names=lang.separator.join(f"{string_name(string, lang)} ({local_date(string['day'])})" for string in others)))
    if unconfirmed:
        lines.append(unconfirmed_sentence(unconfirmed, lang))
    used = {string["day"] for string in asked} | {string["cemented"] for string in asked if string["cemented"]}
    return "\n".join(lines), used


def answer_topic(topic, question, code, date_from, date_to, limit):
    lang = ReportLanguage(report_language(question))
    text = lang.text

    def result(answer, sources=(), status="success", total=0):
        return {"answer": clean_report_text(answer), "sources": list(sources), "context_count": total, "status": status,
                "answer_mode_used": "drilling_engineer", "language": lang.code}

    try:
        start = date.fromisoformat(date_from).isoformat() if date_from else None
        end = date.fromisoformat(date_to).isoformat() if date_to else None
    except ValueError:
        return result(text("تاریخ آغاز و پایان را با قالب میلادی YYYY-MM-DD وارد کنید.",
                           "Enter dates in Gregorian YYYY-MM-DD format."), status="error")
    rows = load_report_rows(code, start, end)
    if not rows:
        return result(text("برای چاه **{code}** در بازهٔ انتخاب‌شده گزارش روزانه‌ای پیدا نشد.",
                           "No daily reports were found for well **{code}** in the selected date range.", code=code),
                      status="no_results")
    days = group_days(rows)
    answer, used = loss_answer(code, days, lang) if topic == "loss" else strings_answer(question, code, days, lang)
    sources = day_sources(code, {day: records for day, records in days.items() if day in used}, lang)
    return result(answer, sources[:max(1, limit)], total=len(sources))
