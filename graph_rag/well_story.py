"""The summary of a whole well, told in the order it was drilled.

Rig-up, then each hole (mud weight, depth, casing, cement returns), then the directional phase (KOP, maximum
angle, casing or a changed programme). A hole ends where the next casing or liner string was run. Every
sentence comes from a DDR record; what is not recorded is said to be missing, never guessed.
"""

from __future__ import annotations

import re

from graph_rag.drilling_report import (
    highest_inclination, is_liner_job, liner_lap_status, local_date, measured_depths, positive,
)

# The DDR forms ask for mud weight in pcf and cement return in bbl.
MUD_UNIT = "pcf"
RETURN_UNIT = "bbl"
QUOTE_LENGTH = 160

ORDINALS = (
    ("اول", "first"), ("دوم", "second"), ("سوم", "third"), ("چهارم", "fourth"), ("پنجم", "fifth"),
    ("ششم", "sixth"), ("هفتم", "seventh"), ("هشتم", "eighth"), ("نهم", "ninth"), ("دهم", "tenth"),
)
DRILLING = {"drilling time", "vertical drilling time", "directional drilling time"}
RIG_UP = re.compile(r"\brig(?:ging)?[\s-]*up\b")
PROGRAMME_CHANGE = re.compile(
    r"\bprogram(?:me)?\s+(?:(?:was|is|has|been)\s+){0,2}(?:chang|modif|revis|amend)\w*"
    r"|\b(?:chang|modif|revis|amend)\w*\s+(?:(?:in|of|to|the|drilling|well|casing)\s+){0,4}program(?:me)?\b"
    r"|\bnew\s+(?:drilling|well|casing)\s+program(?:me)?\b"
    r"|(?:تغییر|اصلاح|بازنگری)\s+(?:در\s+)?برنامه",
    re.IGNORECASE,
)


def activity(operation):
    return {part.strip().casefold() for part in (operation.get("activity_path") or "").split("/")}


def in_order(operations):
    return sorted(operations, key=lambda row: str(row.get("start_time") or ""))


def clock(value):
    text = str(value or "")[:5]
    return text if re.fullmatch(r"\d\d:\d\d", text) else None


def inches(size):
    """9 5/8", 9-5/8 and 9.625 are the same size."""
    match = re.match(r"\s*(\d+(?:\.\d+)?)(?:[\s-]+(\d+)/(\d+))?", str(size or ""))
    if not match or re.match(r"\s*\d+/", str(size)):
        return None
    whole, top, bottom = match.groups()
    return round(float(whole) + (int(top) / int(bottom) if top and int(bottom) else 0), 3)


def rig_up_finished(days):
    """End of the last rig-up logged before drilling began; later ones are for casing or logging tools."""
    found = None
    for day, records in days.items():
        for operation in in_order(records["OperationBlock"]):
            path = activity(operation)
            if path & DRILLING:
                return found
            if any(RIG_UP.search(part) for part in path):
                end = clock(operation.get("end_time"))
                found = day, "24:00" if end == "00:00" else end
        if drilled(records):
            return found
    return found


def drilled(records):
    return any(activity(row) & DRILLING for row in records["OperationBlock"]) or any(
        row["toPoint"] > row["fromPoint"] for row in measured_depths([records]))


def directional_start(days):
    for day, records in days.items():
        if any("directional drilling time" in activity(row) for row in records["OperationBlock"]) or any(
                positive(row.get("KOP")) for row in records["DirectionalSection"]):
            return day
    return None


def casing_strings(days):
    """One entry per string, in running order: its pipe rows can be spread over rows and days."""
    strings = {}
    for day, records in days.items():
        for row in records["CasingLinerSection"]:
            kind = (row.get("stringType") or "").strip()
            if "tubing" in kind.casefold():
                continue
            size = row.get("stringSize")
            string = strings.setdefault(
                (kind.casefold(), inches(size) or size), {"day": day, "kind": kind, "size": size, "shoe": None})
            string["shoe"] = max(filter(None, (string["shoe"], positive(row.get("ShoeDepth")))), default=None)
    return list(strings.values())


def assign_cement(days, strings):
    """A job goes to the latest string of its size run by then; without a known size, to the latest string."""
    for string in strings:
        string["jobs"] = []
    for day, records in days.items():
        run = [string for string in strings if string["day"] <= day]
        for job in records["CementJob"]:
            size = inches(job.get("stringSize"))
            same = [string for string in run if size is not None and inches(string["size"]) == size]
            unknown = size is None or all(inches(string["size"]) != size for string in strings)
            target = same or (run if unknown else [])
            if target:
                target[-1]["jobs"].append((day, job))


def first_mud(days):
    for day, records in days:
        for row in records["MudProperties"]:
            for key in ("reportedWeight", "minWeight", "maxWeight"):
                if positive(row.get(key)) is not None:
                    return day, row[key]
    return None


def deepest(days):
    return max((row["toPoint"] for row in measured_depths(records for _, records in days)), default=None)


def cement_sentences(string, lang):
    text = lang.text
    if not string["jobs"]:
        return [text("سیمان‌کاری آن ثبت نشده است.", "No cement job is recorded for it.")]
    sentences = []
    for index, (day, job) in enumerate(string["jobs"]):
        returned = job.get("cementReturn")
        if positive(returned) is not None:
            outcome = text("برگشت سیمان مشاهده شد ({value})", "cement returns were observed ({value})",
                           value=lang.number(returned, RETURN_UNIT))
        elif returned is not None:
            # 0 is also what the form saves when nobody typed a value.
            outcome = text("برگشت سیمان ثبت نشده است (مقدار {value})", "no cement returns were recorded ({value})",
                           value=lang.number(returned, RETURN_UNIT))
        else:
            outcome = text("وضعیت برگشت سیمان ثبت نشده است", "cement returns are not recorded")
        if is_liner_job(job):
            outcome += text("؛ ", "; ") + liner_lap_status(job, lang)
        if job.get("jobFailed"):
            outcome += text("؛ عملیات ناموفق ثبت شده است", "; the job is recorded as failed")
        if index == 0:
            sentences.append(text("در {day} سیمان‌کاری شد؛ {outcome}.", "It was cemented on {day}; {outcome}.",
                                  day=local_date(day), outcome=outcome))
        else:
            sentences.append(text("سیمان‌کاری دیگر ({kind}) در {day}: {outcome}.",
                                  "Further cement job ({kind}) on {day}: {outcome}.",
                                  kind=lang.label(job.get("jobType")), day=local_date(day), outcome=outcome))
    return sentences


def string_sentences(string, lang):
    text = lang.text
    size = text(" سایز {size}", " size {size}", size=string["size"]) if string["size"] else ""
    shoe = (text("، با عمق کفشک {depth}", ", with the shoe at {depth}", depth=lang.number(string["shoe"], lang.metres))
            if string["shoe"] else "")
    kind = lang.label(string["kind"], text("جداری/آستری", "Casing/liner"))
    return [text("{kind}{size} در {day} رانده شد{shoe}.", "{kind}{size} was run on {day}{shoe}.",
                 kind=kind, size=size, day=local_date(string["day"]), shoe=shoe), *cement_sentences(string, lang)]


def programme_changes(days, start, lang):
    """Sidetracks ticked on the Directional form, and daily-report lines that mention a changed programme."""
    text = lang.text
    sentences = []
    quotes = []
    for day, records in days.items():
        if day < start:
            continue
        for row in records["DirectionalSection"]:
            if row.get("SideTrack"):
                sentences.append(text("انحراف جانبی (sidetrack) در {day} ثبت شده است.",
                                      "A sidetrack was recorded on {day}.", day=local_date(day)))
        sources = [row.get("description") for row in records["OperationBlock"]]
        sources += [row.get("text") for row in records["Summary"]]
        for source in filter(None, sources):
            line = next((line for line in source.splitlines() if PROGRAMME_CHANGE.search(line)), None)
            if line:
                line = " ".join(line.split())
                at = max(0, PROGRAMME_CHANGE.search(line).start() - 40) if len(line) > QUOTE_LENGTH else 0
                cut = line[at:at + QUOTE_LENGTH].strip()
                quotes.append((day, ("…" if at else "") + cut + ("…" if at + QUOTE_LENGTH < len(line) else "")))
                break
    for day, quote in quotes[:2]:
        sentences.append(text("در گزارش {day} به تغییر برنامه اشاره شده است: «{quote}».",
                              "The report of {day} mentions a programme change: “{quote}”.",
                              day=local_date(day), quote=quote))
    return list(dict.fromkeys(sentences))


def directional_sentences(days, start, lang):
    text = lang.text
    kop = next((row["KOP"] for records in days.values() for row in records["DirectionalSection"]
                if positive(row.get("KOP")) is not None), None)
    peak = highest_inclination((day, row) for day, records in days.items() if day >= start
                               for row in records["SurveyStation"])
    first = measured_depths([days[start]])
    origin = positive(first[0]["fromPoint"]) if first else None
    began = (text("حفاری جهت‌دار در {day} از عمق {depth} آغاز شد.", "Directional drilling began on {day} from a depth of {depth}.",
                  day=local_date(start), depth=lang.number(origin, lang.metres))
             if origin else text("حفاری جهت‌دار در {day} آغاز شد.", "Directional drilling began on {day}.",
                                 day=local_date(start)))
    sentences = [began,
                 text("عمق آغاز انحراف (KOP) {depth} بود.", "The kick-off point (KOP) was at {depth}.",
                      depth=lang.number(kop, lang.metres)) if kop else
                 text("عمق آغاز انحراف (KOP) در فرم Directional ثبت نشده است.",
                      "The kick-off point (KOP) is not recorded on the Directional form.")]
    if peak:
        sentences.append(text("بیشترین زاویه {angle} در عمق MD {depth} بود.",
                              "The maximum angle reached was {angle} at {depth} MD.",
                              angle=lang.number(peak[1]["INCL"], lang.degrees),
                              depth=lang.number(peak[1]["MD"], lang.metres)))
    else:
        sentences.append(text("بیشترین زاویه ثبت نشده است.", "The maximum angle is not recorded."))
    return sentences


def opening(code, well, days, lang):
    text = lang.text

    def moment(day, time):
        shown = local_date(day)
        return text("{day} ساعت {time}", "{day} at {time}", day=shown, time=time) if time else shown

    rig_up = rig_up_finished(days)
    rig = (text("دکل روی چاه {code} در {when} برپا شد.", "The rig was set up on well {code} on {when}.",
                code=code, when=moment(*rig_up))
           if rig_up else text("زمان برپایی دکل روی چاه {code} در گزارش زمانی ثبت نشده است.",
                               "The time log does not record when the rig was set up on well {code}.", code=code))
    sentences = [rig]
    if not rig_up and well.get("started"):
        sentences.append(text("تاریخ شروع در فرم چاه {day} است.", "The start date on the well form is {day}.",
                              day=local_date(well["started"])))
    if well.get("spud"):
        sentences.append(text("حفاری چاه در {when} آغاز شد (اسپاد).", "The well was spudded on {when}.",
                              when=moment(well["spud"], clock(well.get("spud_time")))))
    return sentences


def hole_name(number, lang):
    if number <= len(ORDINALS):
        return lang.text(*ORDINALS[number - 1])
    return lang.text("شمارهٔ {number}", "number {number}", number=number)


def drilling_sentences(number, days, start, above, lang):
    """The hole up to the directional phase, if any of it was drilled before that."""
    text = lang.text
    hole = hole_name(number, lang)
    begun = next((index for index, (_, records) in enumerate(days) if drilled(records)), None)
    if begun is None:
        return []
    days = days[begun:]
    before = [(day, records) for day, records in days if start is None or day < start]
    if not before:
        return []
    sentences = []
    mud = first_mud(before)
    if mud is None:
        sentences.append(text("حفاری حفرهٔ {hole} در {day} آغاز شد؛ وزن گل ثبت نشده است.",
                              "Drilling of the {hole} hole commenced on {day}; the mud weight is not recorded.",
                              hole=hole, day=local_date(before[0][0])))
    else:
        later = (text("؛ نخستین ثبت در {day}", "; first recorded on {day}", day=local_date(mud[0]))
                 if mud[0] != before[0][0] else "")
        sentences.append(text("حفاری حفرهٔ {hole} در {day} با وزن گل {weight} آغاز شد{later}.",
                              "Drilling of the {hole} hole commenced on {day} using a mud weight of {weight}{later}.",
                              hole=hole, day=local_date(before[0][0]), weight=lang.number(mud[1], MUD_UNIT), later=later))
    depth = deepest(before)
    vertical = any("vertical drilling time" in activity(row) for _, records in before for row in records["OperationBlock"])
    if depth is None or (above is not None and depth <= above):
        sentences.append(text("عمق آن به‌روشنی ثبت نشده است.", "Its depth is not clearly recorded."))
    elif vertical:
        sentences.append(text("این حفره به‌صورت عمودی تا عمق {depth} حفاری شد.",
                              "The hole was drilled vertically to a depth of {depth}.",
                              depth=lang.number(depth, lang.metres)))
    else:
        sentences.append(text("این حفره تا عمق {depth} حفاری شد.", "The hole was drilled to a depth of {depth}.",
                              depth=lang.number(depth, lang.metres)))
    return sentences


def tell(code, well, days, lang):
    """One paragraph per step, for all the reports of one well in date order."""
    text = lang.text
    paragraphs = [opening(code, well, days, lang)]
    start = directional_start(days)
    strings = casing_strings(days)
    assign_cement(days, strings)
    entries = list(days.items())
    above = None
    number = 0
    position = 0
    announced = False
    for string in [*strings, None]:
        end = next((index + 1 for index, (day, _) in enumerate(entries) if string and day == string["day"]), len(entries))
        section = entries[position:end]
        position = max(position, end)
        depth = deepest(section)
        advanced = any(drilled(records) for _, records in section) and (
            string is not None or above is None or (depth is not None and depth > above))
        directional = start is not None and any(day >= start for day, _ in section)
        paragraph = []
        if advanced:
            number += 1
            paragraph += drilling_sentences(number, section, start, above, lang)
        if directional and not announced:
            announced = True
            paragraph += directional_sentences(days, start, lang)
        if advanced and directional:
            hole = hole_name(number, lang)
            paragraph.append(
                text("حفرهٔ {hole} به‌صورت جهت‌دار تا عمق {depth} حفاری شد.",
                     "The {hole} hole was drilled directionally to a depth of {depth}.",
                     hole=hole, depth=lang.number(depth, lang.metres))
                if depth is not None else
                text("عمق حفرهٔ {hole} به‌روشنی ثبت نشده است.", "The depth of the {hole} hole is not clearly recorded.",
                     hole=hole))
        if string:
            paragraph += string_sentences(string, lang)
        elif advanced:
            paragraph.append(text("برای این حفره هنوز جداری یا آستری ثبت نشده است.",
                                  "No casing or liner run is recorded for this hole yet."))
        paragraphs.append(paragraph)
        above = max(filter(None, (above, depth)), default=None)
    if start is not None:
        changes = programme_changes(days, start, lang)
        paragraphs.append(changes or [text("پس از آغاز حفاری جهت‌دار، تغییری در برنامهٔ حفاری ثبت نشده است.",
                                           "No change to the drilling programme is recorded after directional drilling began.")])
    return "\n\n".join(" ".join(paragraph) for paragraph in paragraphs if paragraph)
