def _records_matching_phrases(records, phrases: list[str]) -> list:
    matched = []
    for record in records:
        summary = (record.get("summary") or "").lower()
        if any(phrase.lower() in summary for phrase in phrases):
            matched.append(record)
    return matched


def format_mud_phrase_answer(phrases: list[str], records) -> str | None:
    """Deterministic answer when the question asks for mud on phrase-matched reports."""
    matched = _records_matching_phrases(records, phrases)
    if not matched:
        return None

    label = phrases[0] if phrases else "the search phrase"
    note = ""
    if "kick" in label.lower() and "off" in label.lower():
        note = (
            "Note: in directional drilling, \"kicked off\" means starting the curve/build section, "
            "not a well-control kick.\n\n"
        )

    lines = [f"{note}Reports mentioning \"{label}\" and the mud used:"]
    for record in matched:
        mud = record.get("mudType") or record.get("mudTypeName") or "not recorded"
        weights = ""
        lo, hi = record.get("mudMinWeight"), record.get("mudMaxWeight")
        if lo is not None or hi is not None:
            weights = f" ({lo or '?'}-{hi or '?'} ppg)"
        excerpt = (record.get("summary") or "")[:140].strip()
        lines.append(
            f"- **{record.get('wellcode')}** ({record.get('date')}): **{mud}**{weights} — {excerpt}"
        )
    return "\n".join(lines)


def generate_simple_answer(question: str, records) -> str:
    if not records:
        return "No relevant drilling reports found."

    question_lower = question.lower()

    if "stuck pipe" in question_lower:
        stuck_reports = _records_matching_phrases(records, ["stuck pipe", "stuck"])
        if stuck_reports:
            answer = f"Found {len(stuck_reports)} reports mentioning stuck pipe issues:\n"
            for r in stuck_reports[:3]:
                answer += f"- {r.get('wellcode')} on {r.get('date')}: {r.get('summary', '')[:100]}...\n"
            return answer

    if "kicked off" in question_lower or "kick off" in question_lower:
        phrase_answer = format_mud_phrase_answer(["kicked off"], records)
        if phrase_answer and "mud" in question_lower:
            return phrase_answer

    answer = f"Found {len(records)} relevant reports. Top matches:\n"
    for r in records[:3]:
        answer += f"- {r.get('wellcode')} on {r.get('date')}: {r.get('summary', '')[:100]}...\n"
    return answer


def format_cypher_records_as_answer(cypher_records: list) -> str:
    answer = f"Query Results ({len(cypher_records)} records):\n\n"
    priority_fields = ["wellcode", "bitType", "bitName", "location", "rig", "area", "contractor", "date", "xutm", "yutm"]
    for i, r in enumerate(cypher_records, 1):
        answer += f"{i}. "
        shown_keys = set()
        for key in priority_fields:
            if key in r and r[key] is not None and str(r[key]).strip():
                answer += f"{key}: {r[key]}, "
                shown_keys.add(key)
        for key, value in r.items():
            if key not in shown_keys and value is not None and str(value).strip():
                answer += f"{key}: {value}, "
        answer = answer.rstrip(", ") + "\n\n"
    return answer
