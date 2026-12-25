"""Build a localized drilling-engineering report from scoped source records."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from itertools import groupby
import re

from jdatetime import date as persian_date

from graph_rag.dataset_filter import report_dataset_filter, well_dataset_filter
from graph_rag.neo4j_client import get_driver
from graph_rag.wells import effective_wellcode, search_well_codes

# The DDR forms ask for mud weight in pcf.
MUD_UNIT = "pcf"

RECORD_TYPES = {
    "DailyDepth": ("اندازه‌گیری عمق", "Depth measurements"),
    "OperationBlock": ("عملیات زمان‌بندی‌شده", "Logged operations"),
    "MudProperties": ("دادهٔ گل", "Mud measurements"),
    "SurveyStation": ("ایستگاه پیمایش", "Survey stations"),
    "DirectionalSection": ("اطلاعات مسیر چاه", "Directional records"),
    "CasingLinerSection": ("جداری یا آستری", "Casing and liner records"),
    "CementJob": ("نتیجهٔ سیمان‌کاری", "Cement jobs"),
    "FormationLoss": ("هرزروی سازند", "Formation losses"),
}
STAGES = {
    "vertical": ("حفاری عمودی", "Vertical drilling"),
    "directional": ("حفاری جهت‌دار", "Directional drilling"),
    "mixed": ("حفاری عمودی و جهت‌دار در یک روز", "Vertical and directional drilling on the same day"),
}
PERSIAN_LABELS = {
    "casing": "جداری", "liner": "آستری", "tie back": "تای‌بک",
    "top job": "سیمان‌کاری تکمیلی از بالا", "water base": "پایه‌آبی",
}
RECORD_REFERENCE = re.compile(r"`?(?:[A-Za-z_][A-Za-z_0-9]*\.)+[A-Za-z_][A-Za-z_0-9]*#\d+`?")


def report_language(question):
    return "fa" if re.search(r"[\u0621-\u063a\u0641-\u064a\u0671-\u06d3]", question) else "en"


def clean_report_text(text):
    """Hide database identifiers, including those in previously saved replies."""
    return RECORD_REFERENCE.sub("", text).strip()


class ReportLanguage:
    def __init__(self, code):
        self.code = code
        self.unknown = self.text("ثبت نشده", "Not recorded")
        self.metres = self.text("متر", "m")
        self.degrees = self.text("درجه", "°")
        self.separator = self.text("، ", ", ")

    def text(self, persian, english, **values):
        return (persian if self.code == "fa" else english).format(**values)

    def label(self, value, fallback=None):
        if not value:
            return fallback or self.unknown
        value = str(value).strip()
        return PERSIAN_LABELS.get(value.casefold(), value) if self.code == "fa" else value

    def number(self, value, unit=""):
        if value is None:
            return self.unknown
        if isinstance(value, float):
            value = f"{value:,.2f}".rstrip("0").rstrip(".")
        elif isinstance(value, int):
            value = f"{value:,}"
        return f"{value} {unit}".strip()


def local_date(value):
    return persian_date.fromgregorian(date=date.fromisoformat(str(value))).strftime("%Y/%m/%d")


def positive(value):
    return value if value is not None and value > 0 else None


def load_report_rows(code, start, end):
    well_scope, well_params = well_dataset_filter("w")
    report_scope, report_params = report_dataset_filter("d")
    with get_driver().session() as session:
        rows = session.run(
            f"""
            MATCH (w:Well {{wellcode: $code}})-[:HAS_DAILY_REPORT]->(d:DailyReport)
            WHERE d.wellcode = $code
              AND coalesce(w.excluded_from_crosswalk, false) = false
              AND coalesce(d.excluded_from_crosswalk, false) = false
              AND ($start IS NULL OR d.date >= date($start))
              AND ($end IS NULL OR d.date <= date($end)){well_scope}{report_scope}
            OPTIONAL MATCH (d)-[:HAS_DAILY_DEPTH|HAS_OPERATION_BLOCK|USED_MUD|HAS_SURVEY_STATION|
                                HAS_DIRECTIONAL_SECTION|HAS_CASING_LINER_SECTION|HAS_CEMENT_JOB|HAS_FORMATION_LOSS]->(n:Drilling3Record)
            RETURN toString(d.date) AS day, toString(w.spudDate) AS spud, w.spudTime AS spud_time,
                   toString(w.startDate) AS started,
                   d.summary AS summary,
                   head([label IN labels(n) WHERE label IN $labels]) AS kind,
                   properties(n) AS record
            ORDER BY day, n.sourceId
            """,
            code=code, start=start, end=end, labels=list(RECORD_TYPES), **(well_params | report_params),
        )
        return rows.data()


def group_days(rows):
    """{day: {record type: rows}} in date order, with the day's report text under Summary."""
    days = defaultdict(lambda: defaultdict(list))
    for row in rows:
        day_rows = days[row["day"]]
        if row["kind"]:
            day_rows[row["kind"]].append(row["record"])
        if row.get("summary") and not day_rows["Summary"]:
            day_rows["Summary"].append({"text": row["summary"]})
    return days


def day_sources(code, days, lang):
    sources = []
    for day, records in reversed(days.items()):
        counts = {kind: len(items) for kind, items in records.items()
                  if items and kind in RECORD_TYPES}
        if counts:
            sources.append({
                "wellcode": code, "date": day, "display_date": local_date(day),
                "summary": lang.separator.join(f"{lang.text(*RECORD_TYPES[kind])} ({count})" for kind, count in counts.items()),
            })
    return sources


def stage_for_day(records):
    stages = set()
    for op in records["OperationBlock"]:
        # Match hierarchy entries, so e.g. waiting on directional tools is not drilling.
        path = {part.strip().casefold() for part in (op.get("activity_path") or "").split("/")}
        if "directional drilling time" in path:
            stages.add("directional")
        if "vertical drilling time" in path:
            stages.add("vertical")
    if len(stages) > 1:
        return "mixed"
    return next(iter(stages), None)


def mud_weight_text(rows, lang):
    weights = [
        value for row in rows for key in ("minWeight", "maxWeight", "reportedWeight")
        if (value := positive(row.get(key))) is not None
    ]
    if not weights:
        return None
    low, high = lang.number(min(weights)), lang.number(max(weights))
    bounds = low if low == high else lang.text("{low} تا {high}", "{low} to {high}", low=low, high=high)
    types = lang.separator.join(sorted({lang.label(r["mudTypeName"]) for r in rows if r.get("mudTypeName")}))
    suffix = f" ({types})" if types else ""
    return f"{bounds} {MUD_UNIT}{suffix}"


def measured_depths(days):
    depths = [rows["DailyDepth"][0] for rows in days if len(rows["DailyDepth"]) == 1]
    return [
        row for row in depths
        if row.get("fromPoint") is not None and row.get("toPoint") is not None
        and 0 <= row["fromPoint"] <= row["toPoint"]
    ]


def stage_lines(days, lang):
    classified = [(day, kind, rows) for day, rows in days.items() if (kind := stage_for_day(rows))]
    for kind, entries in groupby(classified, key=lambda entry: entry[1]):
        group = list(entries)
        first, last = local_date(group[0][0]), local_date(group[-1][0])
        date_range = first if first == last else lang.text("از {first} تا {last}", "{first} to {last}",
                                                          first=first, last=last)
        heading = lang.text("**{stage}**، {dates} ({count} روز دارای ثبت)",
                            "**{stage}**, {dates} (days with records: {count})",
                            stage=lang.text(*STAGES[kind]), dates=date_range, count=len(group))
        depths = measured_depths(rows for _, _, rows in group)
        if kind == "mixed":
            depth = lang.text("عمق روزانه بین دو نوع حفاری تفکیک نشده",
                              "The daily depth record does not separate the two drilling types")
        elif depths:
            depth = lang.text("بازهٔ عمق روزهای تک‌رکوردی از {start} تا {end}",
                              "Days with a single depth record span {start} to {end}",
                              start=lang.number(min(r["fromPoint"] for r in depths)),
                              end=lang.number(max(r["toPoint"] for r in depths), lang.metres))
        else:
            depth = lang.text("بازهٔ قابل انتساب عمق ثبت نشده", "No depth interval can be assigned to this phase")
        mud = [row for _, _, rows in group for row in rows["MudProperties"]]
        weights = mud_weight_text(mud, lang)
        mud_line = (lang.text("وزن گل ثبت‌شده {weights}", "Recorded mud weight: {weights}", weights=weights)
                    if weights else lang.text("وزن گل در روزهای این مرحله ثبت نشده",
                                               "Mud weight was not recorded for these days"))
        yield f"- {heading}. {depth}. {mud_line}."


def highest_inclination(stations):
    return max(
        ((day, row) for day, row in stations
         if positive(row.get("MD")) is not None and row.get("INCL") is not None and 0 <= row["INCL"] <= 180),
        key=lambda item: (item[1]["INCL"], item[1]["MD"]), default=None,
    )


def survey_lines(days, lang):
    stations = [
        (day, row) for day, rows in days.items() for row in rows["SurveyStation"]
        if positive(row.get("MD")) is not None
    ]
    lines = []
    deepest = max(stations, key=lambda item: item[1]["MD"], default=None)
    if deepest:
        day, row = deepest
        lines.append(lang.text("- بیشترین عمق پیمایش (MD) **{depth}** در {day}.",
                               "- Deepest survey station: **{depth} MD** on {day}.",
                               depth=lang.number(row["MD"], lang.metres), day=local_date(day)))
    highest = highest_inclination(stations)
    if highest:
        day, row = highest
        azimuth = row.get("AZ")
        azimuth = azimuth if azimuth is not None and 0 <= azimuth <= 360 else None
        lines.append(lang.text(
            "- حداکثر زاویهٔ ثبت‌شده **{angle}** در عمق MD {depth} در {day}، آزیموت همان ایستگاه **{azimuth}**.",
            "- Maximum recorded inclination: **{angle}** at {depth} MD on {day}. Azimuth at that station: **{azimuth}**.",
            angle=lang.number(row["INCL"], lang.degrees), depth=lang.number(row["MD"], lang.metres),
            day=local_date(day), azimuth=lang.number(azimuth, lang.degrees),
        ))
    for day, records in days.items():
        for row in records["DirectionalSection"]:
            if positive(row.get("KOP")) is not None:
                lines.append(lang.text("- عمق آغاز انحراف (KOP) {depth} در {day}.",
                                       "- Kickoff point (KOP): {depth} on {day}.",
                                       depth=lang.number(row["KOP"], lang.metres), day=local_date(day)))
    if not any(positive(row.get("KOP")) for rows in days.values() for row in rows["DirectionalSection"]):
        from graph_rag.well_story import kop_from_log
        if kop := kop_from_log(days):
            day, depth, quote = kop
            lines.append(lang.text("- عمق آغاز انحراف (KOP) {depth}، از گزارش {day}: «{quote}».",
                                   "- Kickoff point (KOP): {depth}, from the report of {day}: “{quote}”.",
                                   depth=lang.number(depth, lang.metres), day=local_date(day), quote=quote))
    return lines


def completion_lines(days, lang, *, casing, cement):
    """The Casing and Cement form rows; a row copied from day to day is one line with its first and last day."""
    lines = {}
    for day, rows in days.items():
        for row in rows["CasingLinerSection"] if casing else ():
            lines.setdefault(casing_row_text(row, lang), []).append(day)
        for row in rows["CementJob"] if cement else ():
            lines.setdefault(cement_row_text(row, lang), []).append(day)
    for line, dates in lines.items():
        first, last = local_date(dates[0]), local_date(dates[-1])
        when = first if first == last else lang.text("{first} تا {last} ({count} ثبت)", "{first} to {last} ({count} entries)",
                                                     first=first, last=last, count=len(dates))
        yield lang.text("- {when}، {line}", "- {when}, {line}", when=when, line=line)


def casing_row_text(row, lang):
    return lang.text(
        "**{kind}**، سایز {size}، عمق کفشک {shoe}، هم‌پوشانی آستری {lap}.",
        "**{kind}**. Size: {size}. Shoe depth: {shoe}. Liner overlap: {lap}.",
        kind=lang.label(row.get("stringType"), lang.text("جداری/آستری", "Casing/liner")),
        size=row.get("stringSize") or lang.unknown,
        shoe=lang.number(positive(row.get("ShoeDepth")), lang.metres),
        lap=lang.number(positive(row.get("LinerLap")), lang.metres),
    )


def cement_row_text(row, lang):
    outcome = {
        True: lang.text("ناموفق", "Failed"),
        False: lang.text("عدم شکست ثبت شده", "Recorded as not failed"),
        None: lang.unknown,
    }[row.get("jobFailed")]
    line = lang.text(
        "**سیمان‌کاری {kind}**، سایز {size}، عمق رشته {depth}. "
        "سیمان برگشتی **{returned}**، ارتفاع سیمان روی هم‌پوشانی آستری **{lap}**، "
        "ارتفاع داخل جداری {height}. وضعیت شکست عملیات: {outcome}.",
        "**cement job – {kind}**. Size: {size}. String depth: {depth}. "
        "Cement returns: **{returned}**. Cement height over the liner lap: **{lap}**. "
        "Cement height inside the casing: {height}. Job status: {outcome}.",
        kind=lang.label(row.get("jobType"), lang.text("جداری/آستری", "Casing/liner")),
        size=row.get("stringSize") or lang.unknown,
        depth=lang.number(positive(row.get("stringDepth")), lang.metres),
        returned=lang.number(row.get("cementReturn")),
        lap=lang.number(row.get("heightOnLinerLap")),
        height=lang.number(row.get("heightInsideCasing")), outcome=outcome,
    )
    if row.get("cementQuality"):
        line += lang.text(" کیفیت ثبت‌شده: «{note}».", " Recorded quality note: “{note}”.", note=row["cementQuality"])
    if row.get("failReason"):
        line += lang.text(" علت ثبت‌شده: «{note}».", " Recorded failure reason: “{note}”.", note=row["failReason"])
    return line


def report_sections(question):
    question = question.casefold().replace("ي", "ی").replace("ك", "ک")
    if re.search(r"خلاصه[ٔ‌]? عملیات|گزارش (?:مهندسی )?حفاری|مرور عملیات|operations summary|overview", question):
        return {"stages", "survey", "casing", "cement"}
    keywords = {
        "stages": r"گل|وزن|عمودی|mud|vertical",
        "survey": r"جهت|مسیر|زاویه|آزیموت|انحراف|پیمایش|inclination|azimuth|direction|survey|kop",
        "casing": r"جداری|آستری|کفشک|casing|liner|shoe",
        "cement": r"سیمان|سیماکاری|cement",
    }
    sections = {key for key, pattern in keywords.items() if re.search(pattern, question)}
    return sections or {"stages", "survey", "casing", "cement"}


def wants_summary(question):
    return bool(re.search(r"خلاصه|چکیده|\bsummar(?:y|ize|ise)\b|\bbrief(?:ly)?\b|\boverview\b", question, re.I))


REPORT_REQUEST = re.compile(
    r"گزارش[\s\u200c]*(?:کامل|مفصل|مهندسی|حفاری|عملیات|چاه)|مرور[\s\u200c]*عملیات"
    r"|\b(?:drilling|engineering|detailed|full|well|operations?|daily)\s+report\b|\breport\s+(?:on|for|of)\s+(?:the\s+)?well\b",
    re.IGNORECASE,
)


def is_report_request(question):
    """A summary or a report of the well, which the fixed-rule report answers (assistant mode)."""
    text = (question or "").casefold().replace("ي", "ی").replace("ك", "ک")
    return wants_summary(text) or bool(REPORT_REQUEST.search(text))


LINER_LAP = re.compile(
    r"\bliner\s+(?:lap|top)\b|\b(?:lap|top)\s+of\s+(?:the\s+)?liner\b"
    r"|(?:لبه|هم[\s‌-]*پوشانی)(?:[ٔ‌ی\s])*(?:بالای\s+)?(?:آستری|لاینر)"
)
SHOE_TRACK = re.compile(r"\bshoe\b|کفشک")
LAP_OBSERVATIONS = {
    "hard": "hard", "hard cement": "hard", "cement hard": "hard", "cement was hard": "hard",
    "سخت": "hard", "سیمان سخت": "hard", "سیمان سخت بود": "hard",
    "soft": "soft", "soft cement": "soft", "cement soft": "soft", "cement was soft": "soft",
    "نرم": "soft", "سیمان نرم": "soft", "سیمان نرم بود": "soft",
    "no cement": "absent", "cement absent": "absent", "no cement found": "absent",
    "سیمان نبود": "absent", "فاقد سیمان": "absent", "سیمان وجود نداشت": "absent",
    "cement present": "present", "cement found": "present",
    "سیمان وجود داشت": "present", "سیمان مشاهده شد": "present",
}


def is_liner_job(job):
    return (job.get("jobType") or "").strip().casefold() in {"liner", "آستری", "لاینر"}


def liner_lap_status(job, lang):
    text = lang.text
    height = job.get("heightOnLinerLap")
    note = (job.get("cementQuality") or "").casefold().replace("ي", "ی").replace("ك", "ک")
    observations = set()
    for clause in re.split(r"[;؛,،\r\n]+", note):
        if LINER_LAP.search(clause) and not SHOE_TRACK.search(clause):
            observation = LINER_LAP.sub(" ", clause)
            observation = re.sub(r"\b(?:on|at|over|the)\b|روی", " ", observation)
            observation = " ".join(re.findall(r"[\w‌]+", observation))
            if observation in LAP_OBSERVATIONS:
                observations.add(LAP_OBSERVATIONS[observation])

    positive_height = height is not None and height > 0
    qualities = observations & {"hard", "soft"}
    if "absent" in observations and (positive_height or observations - {"absent"}):
        status = text("داده‌های وجود سیمان متناقض‌اند و کیفیت قابل تعیین نیست",
                      "the cement-presence records conflict and quality is undetermined")
    elif "absent" in observations:
        status = text("صراحتاً نبود سیمان ثبت شده", "no cement was explicitly reported")
    elif qualities == {"hard"}:
        status = text("سیمان وجود داشت و سخت بود", "cement was present and hard")
    elif qualities == {"soft"}:
        status = text("سیمان وجود داشت و نرم بود", "cement was present and soft")
    elif qualities:
        status = text("سیمان وجود داشت و کیفیت سخت و نرم هر دو ثبت شده",
                      "cement was present, with both hard and soft recorded")
    elif positive_height or "present" in observations:
        status = text("سیمان وجود داشت؛ کیفیت سخت یا نرم مشخص نیست",
                      "cement was present; hardness was not specified")
    else:
        status = text("وجود سیمان تأیید نشده و کیفیت مشخص نیست",
                      "cement presence is unconfirmed and quality is unknown")

    if height is not None:
        status += text(" (ارتفاع ثبت‌شده: {height})", " (recorded height: {height})", height=lang.number(height))
    unassigned = LAP_OBSERVATIONS.get(" ".join(re.findall(r"[\w‌]+", note)))
    if not observations and unassigned in {"hard", "soft"}:
        quality = text("سخت", "hard") if unassigned == "hard" else text("نرم", "soft")
        status += text("؛ در فیلد مشترک کفشک و لبه «{quality}» ثبت شده و محل مشخص نیست",
                       "; the shared shoe-track/lap field says “{quality}” without a location", quality=quality)
    return text("روی لبهٔ آستری: {status}", "at the liner top: {status}", status=status)


def short_completion(days, lang, sections):
    text = lang.text
    sentences = []
    if "casing" in sections:
        strings = {
            (row.get("stringType"), row["stringSize"]): None
            for records in reversed(days.values()) for row in reversed(records["CasingLinerSection"])
            if row.get("stringSize")
        }
        if strings:
            sizes = [
                text("{kind} سایز {size}", "{kind} size {size}",
                     kind=lang.label(kind, text("جداری/آستری", "casing/liner")), size=size)
                for kind, size in list(strings)[:2]
            ]
            more = text(" و رشته‌های دیگر", " and other strings") if len(strings) > 2 else ""
            sentences.append(text("راندن {strings}{more} ثبت شده است.",
                                  "Running {strings}{more} was recorded.",
                                  strings=lang.separator.join(sizes), more=more))
        elif any(records["CasingLinerSection"] for records in days.values()):
            sentences.append(text("راندن جداری/آستری ثبت شده و سایز آن مشخص نیست.",
                                  "A casing/liner run was recorded without a size."))
    if "cement" in sections:
        jobs = [row for records in reversed(days.values()) for row in reversed(records["CementJob"])]
        job = jobs[0] if jobs else None
        if job is None:
            sentences.append(text("نتیجهٔ سیمان‌کاری ثبت نشده است.", "No cement job result was recorded."))
        else:
            kind = lang.label(job.get("jobType"), text("جداری/آستری", "casing/liner"))
            suffix = text(" سایز {size}", " size {size}", size=job["stringSize"]) if job.get("stringSize") else ""
            detail = text("برگشت سیمان {value}", "cement returns {value}", value=lang.number(job.get("cementReturn")))
            if is_liner_job(job):
                detail += lang.separator + liner_lap_status(job, lang)
            elif job.get("heightInsideCasing") is not None:
                detail += lang.separator + text("ارتفاع سیمان داخل جداری {value}",
                                                "cement height inside casing {value}",
                                                value=lang.number(job["heightInsideCasing"]))
            sentences.append(text("آخرین نتیجهٔ سیمان‌کاری {kind}{suffix}، {detail}.",
                                  "Latest cementing result for {kind}{suffix}: {detail}.",
                                  kind=kind, suffix=suffix, detail=detail))
            if not is_liner_job(job):
                liner = next((row for row in jobs if is_liner_job(row)), None)
                if liner:
                    suffix = text(" سایز {size}", " size {size}", size=liner["stringSize"]) if liner.get("stringSize") else ""
                    sentences.append(text("آخرین آستری{suffix}، {status}.",
                                          "Most recent liner{suffix}, {status}.",
                                          suffix=suffix, status=liner_lap_status(liner, lang)))
    return sentences


def short_report(code, spud, days, lang, sections):
    text = lang.text
    sentences = [
        text("حفاری چاه {code} از {day} آغاز شد.", "Well {code} was spudded on {day}.",
             code=code, day=local_date(spud))
        if spud else text("نخستین گزارش چاه {code} در این بازه مربوط به {day} است.",
                          "The first report for well {code} in this range is dated {day}.",
                          code=code, day=local_date(min(days)))
    ]
    classified = {}
    if sections & {"stages", "survey"}:
        for records in days.values():
            kind = stage_for_day(records)
            if kind:
                classified.setdefault(kind, []).append(records)
    for kind, records in classified.items():
        if kind == "mixed" or (kind == "vertical" and "stages" not in sections):
            continue
        depths = measured_depths(records)
        stage = text(*STAGES[kind])
        if depths:
            extent = (
                text("از عمق {start} تا {end}", "from {start} to {end}",
                     start=lang.number(min(row["fromPoint"] for row in depths)),
                     end=lang.number(max(row["toPoint"] for row in depths), lang.metres))
                if kind == "vertical" else
                text("تا عمق ثبت‌شدهٔ {end}", "to a recorded depth of {end}",
                     end=lang.number(max(row["toPoint"] for row in depths), lang.metres))
            )
        else:
            extent = text("با عمق تفکیک‌نشده", "without a distinct depth interval")
        mud = ""
        if kind == "vertical":
            weight = mud_weight_text([row for day in records for row in day["MudProperties"]], lang)
            mud = (text("، با وزن گل {weight}", ", with mud weight {weight}", weight=weight)
                   if weight else text("، با وزن گل ثبت‌نشده", ", with mud weight unrecorded"))
        sentences.append(text("{stage} {extent}{mud} گزارش شد.", "Records show {stage} {extent}{mud}.",
                              stage=stage if lang.code == "fa" else stage.lower(), extent=extent, mud=mud))
    if "mixed" in classified and not (classified.keys() & {"vertical", "directional"}):
        sentences.append(text("حفاری عمودی و جهت‌دار در یک روز ثبت شده و عمق آن‌ها تفکیک نشده است.",
                              "Vertical and directional drilling were logged on the same day without separate depths."))
    if "survey" in sections:
        peak = highest_inclination(
            (day, row) for day, records in days.items() for row in records["SurveyStation"]
        )
        if peak:
            _, row = peak
            azimuth = row.get("AZ")
            azimuth = azimuth if azimuth is not None and 0 <= azimuth <= 360 else None
            sentences.append(text("بیشترین زاویهٔ پیمایش {angle} با آزیموت {azimuth} بود.",
                                  "The maximum survey inclination was {angle} with an azimuth of {azimuth}.",
                                  angle=lang.number(row["INCL"], lang.degrees),
                                  azimuth=lang.number(azimuth, lang.degrees)))
    sentences.extend(short_completion(days, lang, sections))
    return " ".join(sentences)


def detailed_report(code, spud, days, lang, sections):
    text = lang.text
    lines = [
        text("### گزارش مهندسی حفاری چاه {code}", "### Drilling engineering report for well {code}", code=code),
        text("بازهٔ گزارش‌های موجود به تقویم شمسی از **{first}** تا **{last}** است.",
             "Reports cover **{first}** to **{last}** (Solar Hijri calendar).",
             first=local_date(min(days)), last=local_date(max(days))),
    ]
    if spud:
        lines.append(text("تاریخ ثبت‌شدهٔ شروع حفاری **{day}** است.", "Recorded spud date: **{day}**.",
                          day=local_date(spud)))

    if "stages" in sections:
        lines.append(text("#### توالی حفاری و وزن گل", "#### Drilling sequence and mud weight"))
        lines.extend(list(stage_lines(days, lang)) or [text(
            "نوع حفاری در طبقه‌بندی عملیات این بازه ثبت نشده است.",
            "The activity records do not specify a drilling type in this range.",
        )])
        mud_days = [(day, r["MudProperties"]) for day, r in days.items() if r["MudProperties"]]
        if mud_days:
            mud_summary = mud_weight_text([row for _, records in mud_days for row in records], lang)
            if mud_summary:
                lines.append(text(
                    "در کل بازه، رکوردهای گل از {first} تا {last} وزن **{mud}** را نشان می‌دهند. "
                    "مقادیر این بند بر اساس روزهای ثبت گل است.",
                    "Mud records from {first} to {last} show a weight of **{mud}** on the days it was measured.",
                    first=local_date(mud_days[0][0]), last=local_date(mud_days[-1][0]), mud=mud_summary,
                ))
        ambiguous = sum(len(records["DailyDepth"]) > 1 for records in days.values())
        if ambiguous:
            lines.append(text(
                "در {count} روز چند رکورد عمق ثبت شده و یک عمق قطعی به آن روزها نسبت داده نشده است.",
                "Depth could not be assigned unambiguously on {count} days with multiple depth records.",
                count=ambiguous,
            ))
    if "survey" in sections:
        lines.append(text("#### مسیر چاه و پیمایش", "#### Well trajectory and surveys"))
        lines.extend(survey_lines(days, lang) or [text(
            "پیمایش یا عمق آغاز انحرافِ قابل گزارش در این بازه ثبت نشده است.",
            "No usable survey or kickoff-point measurements were recorded in this range.",
        )])
    if sections & {"casing", "cement"}:
        lines.append(text("#### رشته‌های جداری و آستری و سیمان‌کاری", "#### Casing, liners, and cementing"))
        from graph_rag.well_story import string_bullets
        logged = string_bullets(days, lang)
        if logged:
            # The time log has the real dates; the forms repeat their rows from day to day.
            return "\n\n".join([*lines, *logged])
        lines.extend(list(completion_lines(days, lang, casing="casing" in sections, cement="cement" in sections))
                     or [text("رکورد متناسب با این بخش در بازهٔ انتخاب‌شده پیدا نشد.",
                              "No matching records were found in the selected date range.")])
        if "cement" in sections and any(r["CementJob"] for r in days.values()):
            lines.append(text(
                "مقادیر سیمان برگشتی و ارتفاع سیمان عیناً از فیلدهای منبع آمده‌اند. "
                "واحد در این فیلدها مشخص نشده و مقدار صفر به‌تنهایی وضعیت برگشت یا کیفیت سیمان‌کاری را تعیین نمی‌کند.",
                "Cement return and cement height are shown as recorded. The source fields do not specify units. "
                "A zero value alone does not establish return or cementing quality.",
            ))

    return "\n\n".join(lines)


def build_report(question, wellcode, date_from, date_to, limit):
    lang = ReportLanguage(report_language(question))
    text = lang.text

    def result(answer, *, sources=None, total=0, status="success"):
        return {"answer": clean_report_text(answer), "sources": sources or [], "context_count": total,
                "status": status, "answer_mode_used": "drilling_engineer", "language": lang.code}

    try:
        start = date.fromisoformat(date_from).isoformat() if date_from else None
        end = date.fromisoformat(date_to).isoformat() if date_to else None
    except ValueError:
        return result(text("تاریخ آغاز و پایان را با قالب میلادی YYYY-MM-DD وارد کنید.",
                           "Enter dates in Gregorian YYYY-MM-DD format."), status="error")
    if start and end and start > end:
        return result(text("تاریخ شروع بازه پس از تاریخ پایان است.",
                           "The start date is after the end date."), status="error")
    code = effective_wellcode(question, wellcode) if wellcode else None
    if not code:
        # Compare complete codes in scope, including well formats outside the chat regex.
        codes = search_well_codes(limit=10_000)
        mentioned = [c for c in codes if re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", question.upper())]
        if len(mentioned) == 1:
            code = mentioned[0]
        elif len(codes) == 1 and not mentioned:
            code = codes[0]
        else:
            return result(text("برای تهیهٔ گزارش مهندسی، یک چاه را از فیلتر چاه انتخاب کنید.",
                               "Select a well in the well filter to generate an engineering report."),
                          status="selection_required")

    rows = load_report_rows(code, start, end)
    if not rows:
        return result(text("برای چاه **{code}** در بازهٔ انتخاب‌شده گزارش روزانه‌ای پیدا نشد.",
                           "No daily reports were found for well **{code}** in the selected date range.", code=code),
                      status="no_results")
    days = group_days(rows)
    if not any(items for records in days.values() for kind, items in records.items() if kind in RECORD_TYPES):
        return result(text("برای چاه **{code}** رکورد ساختاریافتهٔ مهندسی در این بازه پیدا نشد.",
                           "No structured engineering records were found for well **{code}** in this range.", code=code),
                      status="no_results")
    sections = report_sections(question)
    if wants_summary(question) and start is None and len(sections) == 4:
        # The whole well from its first day. With a later start, holes could not be numbered.
        from graph_rag.well_story import tell
        answer = tell(code, rows[0], days, lang)
    elif wants_summary(question):
        answer = short_report(code, rows[0]["spud"], days, lang, sections)
    else:
        answer = detailed_report(code, rows[0]["spud"], days, lang, sections)

    sources = day_sources(code, days, lang)
    return result(answer, sources=sources[:max(1, limit)], total=len(sources))
