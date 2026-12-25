"""The summary of a whole well, told in the order it was drilled.

Fleet move and rig set-up, then each hole (mud weight, depth, casing or liner, cement), then the directional
phase (KOP, maximum angle, programme changes). A hole ends where the next string was run.

The time log is the main source for running and cementing: the Casing and Cement forms can be copied from day to
day, so the date of a form row is not the date of the job. For casing the summary looks for cement returns to
surface; for a liner, for cement on the liner lap. What is not recorded is said to be missing, never guessed.
"""

from __future__ import annotations

from datetime import date
import re

from graph_rag.drilling_report import MUD_UNIT, highest_inclination, local_date, measured_depths, positive

# The DDR form asks for cement return in bbl.
RETURN_UNIT = "bbl"
# Runs logged further apart than this belong to different strings.
RUN_GAP_DAYS = 3
# Drilling out a shoe or a rathole is not a new hole.
NEW_HOLE_METRES = 5

ORDINALS = (
    ("اول", "first"), ("دوم", "second"), ("سوم", "third"), ("چهارم", "fourth"), ("پنجم", "fifth"),
    ("ششم", "sixth"), ("هفتم", "seventh"), ("هشتم", "eighth"), ("نهم", "ninth"), ("دهم", "tenth"),
)
DRILLING = {"drilling time", "vertical drilling time", "directional drilling time"}
RUNNING = re.compile(r"casing\s*/\s*liner\s*/\s*running")
CEMENTING = re.compile(r"casing\s+cementing")
RUN = re.compile(r"\b(?:run|rih)\b", re.IGNORECASE)
SIZE = r"\d+(?:\.\d+|[\s-]+\d+/\d+)?"
STRING_WORD = r"(?:[\w.]+\s+){0,2}?(?:f\.?\s*shoe|shoe|csg|casing|lnr|liner|tie[\s-]*back)\b(?!\s*(?:hanger|hgr))"
STRING_SIZE = re.compile(rf"(?<![\d/.-])({SIZE})\s*[\"”″]\s*{STRING_WORD}", re.IGNORECASE)
TAPERED_SIZE = re.compile(rf"(?<![\d/.-])({SIZE})\s*[\"”″]\s*[*x×]\s*({SIZE})\s*[\"”″]\s*{STRING_WORD}", re.IGNORECASE)
RUN_DEPTH = re.compile(r"(?:\bto|@)\s*(\d{2,5}(?:\.\d+)?)\s*(?:mt?s?|meters?)\b", re.IGNORECASE)
PUMPED = re.compile(r"\bmix\w*\s*(?:&|and)\s*pump", re.IGNORECASE)
CEMENT = r"(?:cmt|cement|slurry)"
NO_RETURN = re.compile(
    rf"\b(?:no|without|w/o)\s+(?:\w+\s+){{0,2}}?{CEMENT}\s+(?:return|(?:on|to|at)\s+surf)"
    rf"|\b{CEMENT}\s+returns?\s*[:=]?\s*[\"“]?\s*(?:no|nil|zero)\b", re.IGNORECASE)
RETURNED = re.compile(
    rf"\b(?:return\w*|get|got|obs\w*)\.?\s+(?:\w+\.?\s+){{0,2}}?{CEMENT}\b"
    rf"|\b{CEMENT}\s+return"
    rf"|\b{CEMENT}\s+(?:\w+\s+){{0,3}}?(?:on|to|at)\s+surf(?!\w*\.?\s*sample)", re.IGNORECASE)
LAP = re.compile(
    rf"\b(?:tol|(?:top|lap)\s+of\s+(?:the\s+)?(?:[\d\s/\"”-]+)?(?:liner|lnr)|(?:liner|lnr|l\.)\s*(?:top|lap))\b", re.IGNORECASE)
CEMENT_WORD = re.compile(rf"\b(?:{CEMENT}|toc)\b", re.IGNORECASE)
TAGGED = re.compile(r"\btag", re.IGNORECASE)
KOP = re.compile(r"\bk\.?\s?o\.?\s?p\b\.?[^\d@\n]{0,60}(?:@\s*(\d{3,5}(?:\.\d+)?)|(\d{3,5}(?:\.\d+)?)\s*mt?\b)", re.IGNORECASE)
STUCK = re.compile(r"\bstuck\b", re.IGNORECASE)
# "MW: 66 pcf"; for "MW F/78 to 80 pcf" the weight until then, 78.
MUD_WEIGHT = re.compile(
    r"\b(?:m\.?w\.?|mud\s*weight)[^\d\n]{0,10}(\d{2,3}(?:\.\d+)?)\s*(?:(?:pcf)?\s*to\s*\d{2,3}(?:\.\d+)?\s*)?pcf\b", re.IGNORECASE)
MUD_USED = re.compile(r"\b(\d{2,3}(?:\.\d+)?)\s*pcf\s+mud\b", re.IGNORECASE)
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


def log(days, path):
    """(day, text) of the time-log rows whose activity matches, in order."""
    return [(day, " ".join((row.get("description") or "").split()))
            for day, records in days.items() for row in in_order(records["OperationBlock"])
            if path.search((row.get("activity_path") or "").casefold())]


def excerpt(text, match):
    """The words around a match, so the reader can judge the source line."""
    start, end = max(0, match.start() - 60), min(len(text), match.end() + 90)
    if start:
        start = text.find(" ", start) + 1
    if end < len(text):
        end = max(match.end(), text.rfind(" ", 0, end))
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def report_texts(records):
    """Everything written about a day: the time-log remarks and the report summary."""
    texts = [row.get("description") for row in in_order(records["OperationBlock"])]
    texts += [row.get("text") for row in records["Summary"]]
    return [" ".join(text.split()) for text in texts if text]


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


def drilled(records):
    return any(activity(row) & DRILLING for row in records["OperationBlock"]) or any(
        row["toPoint"] > row["fromPoint"] for row in measured_depths([records]))


def directional_start(days):
    for day, records in days.items():
        if any("directional drilling time" in activity(row) for row in records["OperationBlock"]) or any(
                positive(row.get("KOP")) for row in records["DirectionalSection"]):
            return day
    return None


def tidy(size):
    return f'{re.sub(r"[ -]+", " ", str(size).strip())}"'


def strings_in_log(days):
    """One entry per string that the time log says was run."""
    groups = []
    for day, text in log(days, RUNNING):
        last = groups[-1][-1][0] if groups else None
        apart = last is None or (date.fromisoformat(day) - date.fromisoformat(last)).days > RUN_GAP_DAYS or any(
            last < between < day and drilled(records) for between, records in days.items())
        if apart:
            groups.append([])
        groups[-1].append((day, text))
    strings = []
    for rows in groups:
        ran = [(day, text) for day, text in rows if RUN.search(text)]
        everything = " ".join(text for _, text in rows)
        size = STRING_SIZE.search(everything)
        if not ran or not size:
            continue  # rigging up for a job that is not described
        sizes = [size.group(1)]
        for pair in TAPERED_SIZE.finditer(everything):
            if inches(sizes[0]) in map(inches, pair.groups()):
                sizes = list(pair.groups())
                break
        liner = len(re.findall(r"\b(?:lnr|liner)\b", everything, re.IGNORECASE))
        casing = len(re.findall(r"\b(?:csg|casing)\b", everything, re.IGNORECASE))
        kind = "tie back" if re.search(r"\btie[\s-]*back\b", everything, re.IGNORECASE) else \
            "liner" if liner >= casing else "casing"
        depths = [float(depth) for _, text in ran for depth in RUN_DEPTH.findall(text)]
        stuck = [(day, excerpt(text, match)) for day, text in rows if (match := STUCK.search(text))]
        strings.append({"day": ran[0][0], "last": ran[-1][0], "kind": kind, "sizes": [inches(value) for value in sizes],
                        "size": " × ".join(map(tidy, sizes)), "depth": max(depths, default=None),
                        "stuck": stuck[-1] if stuck else None})
    return strings


def string_kind(name):
    name = (name or "").casefold()
    return "tie back" if "tie" in name else "liner" if "liner" in name else "casing"


def strings_on_form(days):
    """One entry per string on the Casing form; the form can repeat it every day."""
    strings = {}
    for day, records in days.items():
        for row in records["CasingLinerSection"]:
            size = inches(row.get("stringSize"))
            if size is None or "tubing" in (row.get("stringType") or "").casefold():
                continue
            kind = string_kind(row.get("stringType"))
            string = strings.setdefault((kind, size), {
                "day": day, "last": day, "kind": kind, "sizes": [size], "size": tidy(row["stringSize"]).replace('""', '"'),
                "depth": None, "stuck": None})
            string["depth"] = max(filter(None, (string["depth"], positive(row.get("ShoeDepth")))), default=None)
    return list(strings.values())


def kop_from_log(days):
    """(day, depth, quote): the last KOP written up to the start of directional drilling, and the first day it was."""
    start = directional_start(days)
    found = None
    for day, records in days.items():
        if found and start and day > start:
            break
        for text in report_texts(records):
            if match := KOP.search(text):
                depth = float(match.group(1) or match.group(2))
                if not found or found[1] != depth:
                    found = day, depth, excerpt(text, match)
    return found


def casing_strings(days):
    """Strings in running order, and form entries that the time log does not confirm."""
    logged, on_form = strings_in_log(days), strings_on_form(days)
    if not logged:
        return on_form, []
    unconfirmed = []
    for entry in on_form:
        match = next((string for string in logged
                      if string["kind"] == entry["kind"] and entry["sizes"][0] in string["sizes"]), None)
        if match is None:
            unconfirmed.append(entry)
        elif entry["depth"]:
            match["depth"] = entry["depth"]
    return logged, unconfirmed


def attach_cement(days, strings):
    """Cementing after a string was run, and before the next one, belongs to it."""
    forms = [(day, row) for day, records in days.items() for row in records["CementJob"]
             if any(positive(row.get(key)) for key in ("cementReturn", "heightOnLinerLap"))]  # the rest is blank
    cementing = log(days, CEMENTING)
    everything = log(days, re.compile(""))
    for index, string in enumerate(strings):
        until = strings[index + 1]["day"] if index + 1 < len(strings) else "9999"
        rows = [(day, text) for day, text in cementing if string["day"] <= day < until]
        pumped = [day for day, text in rows if PUMPED.search(text)]
        string["cemented"] = pumped[0] if pumped else None
        string["cement_logged"] = bool(rows)
        string["returned"] = next(((not NO_RETURN.search(text), excerpt(text, match)) for _, text in rows
                                   if (match := NO_RETURN.search(text) or RETURNED.search(text))), None)
        at_lap = [(day, excerpt(text, match)) for day, text in everything
                  if pumped and pumped[0] <= day < until and (match := LAP.search(text))]
        string["lap"] = next((line for line in at_lap if CEMENT_WORD.search(line[1])), None)
        string["lap_tagged"] = next((line for line in at_lap if TAGGED.search(line[1])), None)
        string["mud"] = next((float(match.group(1)) for _, text in rows if (match := MUD_USED.search(text))), None)
        key = "heightOnLinerLap" if string["kind"] == "liner" else "cementReturn"
        string["form"] = next(((day, row[key]) for day, row in forms
                               if positive(row.get(key)) and string_kind(row.get("jobType")) == string["kind"]
                               and inches(row.get("stringSize")) in string["sizes"]), None)
        if string["form"] and not string["cemented"]:
            string["cemented"] = string["form"][0]


def first_mud(days):
    """(day, weight, from the time log): the first weight of the section, from the Mud form or a drilling remark."""
    for day, records in days:
        for row in records["MudProperties"]:
            for key in ("reportedWeight", "minWeight", "maxWeight"):
                if positive(row.get(key)) is not None:
                    return day, row[key], False
        for row in in_order(records["OperationBlock"]):
            path, remark = (row.get("activity_path") or "").casefold(), row.get("description") or ""
            if CEMENTING.search(path) or RUNNING.search(path):
                continue
            # "132 pcf mud" may be mud being mixed, except in a drilling remark.
            match = MUD_WEIGHT.search(remark) or (MUD_USED.search(remark) if activity(row) & DRILLING else None)
            if match:
                return day, float(match.group(1)), True
    return None


def deepest(days):
    return max((row["toPoint"] for row in measured_depths(records for _, records in days)), default=None)


def cement_sentences(string, lang):
    text = lang.text
    if not string["cemented"]:
        return [text("سیمان‌کاری در گزارش زمانی آمده، اما روز پمپاژ سیمان مشخص نیست.",
                     "Cementing is in the time log, but the day the cement was pumped is not clear.")
                if string["cement_logged"] else
                text("سیمان‌کاری آن ثبت نشده است.", "No cement job is recorded for it.")]
    sentences = [text("در {day} سیمان‌کاری شد.", "It was cemented on {day}.", day=local_date(string["cemented"]))]
    if string["kind"] == "liner":
        if string["form"]:
            sentences.append(text("ارتفاع سیمان روی هم‌پوشانی آستری (liner lap) {height} ثبت شده است.",
                                  "The recorded cement height on the liner lap is {height}.",
                                  height=lang.number(string["form"][1], lang.metres)))
        elif string["lap"]:
            day, quote = string["lap"]
            sentences.append(text("دربارهٔ سیمان روی هم‌پوشانی آستری (liner lap)، گزارش زمانی {day}: «{quote}».",
                                  "On cement at the liner lap, the time log of {day} says: “{quote}”.",
                                  day=local_date(day), quote=quote))
        elif string["lap_tagged"]:
            day, quote = string["lap_tagged"]
            sentences.append(text("هم‌پوشانی آستری (liner lap) در {day} لمس (tag) شد و در آن‌جا به سیمان اشاره نشده است: «{quote}».",
                                  "The liner lap was tagged on {day}, with no cement mentioned there: “{quote}”.",
                                  day=local_date(day), quote=quote))
        else:
            sentences.append(text("مقدار سیمان روی هم‌پوشانی آستری (liner lap) ثبت نشده است.",
                                  "The amount of cement on the liner lap is not recorded."))
    elif string["kind"] == "casing":
        if string["form"]:
            sentences.append(text("برگشت سیمان به سطح مشاهده شد ({value}).", "Cement returned to surface ({value}).",
                                  value=lang.number(string["form"][1], RETURN_UNIT)))
        elif string["returned"]:
            seen, quote = string["returned"]
            sentences.append(
                text("برگشت سیمان به سطح مشاهده شد (گزارش زمانی: «{quote}»).",
                     "Cement returns were observed (time log: “{quote}”).", quote=quote) if seen else
                text("برگشت سیمان به سطح مشاهده نشد (گزارش زمانی: «{quote}»).",
                     "No cement returns were observed (time log: “{quote}”).", quote=quote))
        else:
            sentences.append(text("برگشت سیمان به سطح در گزارش‌ها نیامده است.",
                                  "The reports do not say whether cement returned to surface."))
    return sentences


def string_name(string, lang):
    kinds = {"casing": ("جداری {size}", "{size} casing"), "liner": ("آستری {size}", "{size} liner"),
             "tie back": ("رشتهٔ تای‌بک {size}", "{size} tie-back")}
    return lang.text(*kinds[string["kind"]], size=string["size"])


def string_sentences(string, lang):
    text = lang.text
    first, last = local_date(string["day"]), local_date(string["last"])
    when = first if first == last else text("{first} تا {last}", "{first} to {last}", first=first, last=last)
    # A tie-back ends at the liner top, so its running depth says little.
    depth = (text(" تا عمق {depth}", " to {depth}", depth=lang.number(string["depth"], lang.metres))
             if string["depth"] and string["kind"] != "tie back" else "")
    sentences = [text("{name}{depth} رانده شد ({when}).", "The {name} was run{depth} ({when}).",
                      name=string_name(string, lang), when=when, depth=depth)]
    if string["stuck"]:
        day, quote = string["stuck"]
        sentences.append(text("گزارش زمانی {day} از گیر کردن رشته می‌گوید: «{quote}».",
                              "The time log of {day} reports the string stuck: “{quote}”.",
                              day=local_date(day), quote=quote))
    return sentences + cement_sentences(string, lang)


def unconfirmed_sentence(strings, lang):
    return lang.text("در فرم جداری این رشته‌ها هم هست که راندن آن‌ها در گزارش زمانی پیدا نشد: {names}.",
                     "The Casing form also lists strings whose running was not found in the time log: {names}.",
                     names=lang.separator.join(string_name(string, lang) for string in strings))


def string_bullets(days, lang):
    """One bullet for each string in the time log; empty when the log has none and only the forms can answer."""
    if not strings_in_log(days):
        return []
    strings, unconfirmed = casing_strings(days)
    attach_cement(days, strings)
    bullets = ["- " + " ".join(string_sentences(string, lang)) for string in strings]
    return bullets + (["- " + unconfirmed_sentence(unconfirmed, lang)] if unconfirmed else [])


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
        for source in report_texts(records):
            if match := PROGRAMME_CHANGE.search(source):
                quotes.append((day, excerpt(source, match)))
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
    logged = None if kop else kop_from_log(days)
    first = measured_depths([days[start]])
    origin = positive(first[0]["fromPoint"]) if first else None
    began = (text("حفاری جهت‌دار در {day} از عمق {depth} آغاز شد.", "Directional drilling began on {day} from a depth of {depth}.",
                  day=local_date(start), depth=lang.number(origin, lang.metres))
             if origin else text("حفاری جهت‌دار در {day} آغاز شد.", "Directional drilling began on {day}.",
                                 day=local_date(start)))
    sentences = [began,
                 text("عمق آغاز انحراف (KOP) {depth} بود.", "The kick-off point (KOP) was at {depth}.",
                      depth=lang.number(kop, lang.metres)) if kop else
                 text("عمق آغاز انحراف (KOP) {depth} بود (گزارش {day}: «{quote}»).",
                      "The kick-off point (KOP) was at {depth} (report of {day}: “{quote}”).",
                      depth=lang.number(logged[1], lang.metres), day=local_date(logged[0]), quote=logged[2]) if logged else
                 text("عمق آغاز انحراف (KOP) ثبت نشده است.",
                      "The kick-off point (KOP) is not recorded.")]
    if peak:
        sentences.append(text("بیشترین زاویهٔ چاه {angle} در عمق MD {depth} بود ({day}).",
                              "The maximum angle reached in the well was {angle} at {depth} MD ({day}).",
                              angle=lang.number(peak[1]["INCL"], lang.degrees),
                              depth=lang.number(peak[1]["MD"], lang.metres), day=local_date(peak[0])))
    else:
        sentences.append(text("بیشترین زاویه ثبت نشده است.", "The maximum angle is not recorded."))
    return sentences


def opening(code, well, lang):
    """The start date is when the fleet begins to move; the rig is set up, ready to drill, at the spud date and time."""
    text = lang.text
    sentences = []
    if well.get("started"):
        sentences.append(text("جابه‌جایی ناوگان به سمت موقعیت چاه {code} در {day} آغاز شد.",
                              "The fleet began moving to the location of well {code} on {day}.",
                              code=code, day=local_date(well["started"])))
    if well.get("spud"):
        day, time = local_date(well["spud"]), clock(well.get("spud_time"))
        when = text("{day} ساعت {time}", "{day} at {time}", day=day, time=time) if time else day
        sentences.append(text("دکل روی چاه {code} در {when} برپا شد (اسپاد).",
                              "The rig was set up on well {code} on {when} (spud).", code=code, when=when))
    else:
        sentences.append(text("تاریخ برپایی دکل (اسپاد) روی چاه {code} ثبت نشده است.",
                              "The date the rig was set up on well {code} (spud) is not recorded.", code=code))
    return sentences


def hole_name(number, lang):
    if number <= len(ORDINALS):
        return lang.text(*ORDINALS[number - 1])
    return lang.text("شمارهٔ {number}", "number {number}", number=number)


def drilling_sentences(number, days, start, above, string, lang):
    """How the hole began, and its vertical part if any of it was drilled before the directional phase."""
    text = lang.text
    hole = hole_name(number, lang)
    begun = next((index for index, (_, records) in enumerate(days) if drilled(records)), None)
    if begun is None:
        return []
    days = days[begun:]
    first = local_date(days[0][0])
    before = [(day, records) for day, records in days if start is None or day < start]
    mud = first_mud(before or days)
    if mud:
        origin = text("، از گزارش زمانی", ", from the time log") if mud[2] else ""
        weight = lang.number(mud[1], MUD_UNIT)
        sentences = [text("حفاری حفرهٔ {hole} در {day} با وزن گل {weight} آغاز شد{origin}.",
                          "Drilling of the {hole} hole commenced on {day} using a mud weight of {weight}{origin}.",
                          hole=hole, day=first, weight=weight, origin=origin)] if mud[0] == days[0][0] else [
            text("حفاری حفرهٔ {hole} در {day} آغاز شد؛ نخستین وزن گل ثبت‌شده {weight} در {later} است{origin}.",
                 "Drilling of the {hole} hole commenced on {day}; the first mud weight recorded was {weight}, on {later}{origin}.",
                 hole=hole, day=first, weight=weight, later=local_date(mud[0]), origin=origin)]
    else:
        sentences = [text("حفاری حفرهٔ {hole} در {day} آغاز شد؛ وزن گل ثبت نشده است.",
                          "Drilling of the {hole} hole commenced on {day}; the mud weight is not recorded.",
                          hole=hole, day=first)]
        if string and string["mud"]:
            sentences.append(text("هنگام سیمان‌کاری در پایان این حفره، وزن گل {weight} بود (گزارش زمانی).",
                                  "The mud weighed {weight} when this hole was later cemented (time log).",
                                  weight=lang.number(string["mud"], MUD_UNIT)))
    if not before:
        return sentences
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
    paragraphs = [opening(code, well, lang)]
    start = directional_start(days)
    strings, unconfirmed = casing_strings(days)
    attach_cement(days, strings)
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
            above is None or depth is None or depth >= above + NEW_HOLE_METRES)
        directional = start is not None and any(day >= start for day, _ in section)
        paragraph = []
        if advanced:
            number += 1
            paragraph += drilling_sentences(number, section, start, above, string, lang)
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
    if unconfirmed:
        paragraphs.append([unconfirmed_sentence(unconfirmed, lang)])
    if start is not None:
        changes = programme_changes(days, start, lang)
        paragraphs.append(changes or [text("پس از آغاز حفاری جهت‌دار، تغییری در برنامهٔ حفاری ثبت نشده است.",
                                           "No change to the drilling programme is recorded after directional drilling began.")])
    return "\n\n".join(" ".join(paragraph) for paragraph in paragraphs if paragraph)
